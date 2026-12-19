"""
Bone re-orientation support.

PSK/PSA bones have an arbitrary rest orientation and no length, so a bone imported with its PSK orientation points in
an arbitrary direction (and every bone has the same length). To make the armature look like a regular FK rig, the bones
can be re-oriented so that they point at their children.

Every bone stores the orientation it had when it was imported (`bone.psk.original_rotation`, in armature space), which is
the orientation it has in PSK/PSA files. The rotation that takes the Blender bone frame to that frame is derived from it:

    R_psk = R_bl @ offset

where `R_bl` is the rest rotation of the bone in armature space (`bone.matrix_local`). The importers and exporters use
the PSK frame (`R_bl @ offset`) in place of the Blender frame, which makes animations interchangeable with the
original (un-reoriented) skeleton. Because the offset is derived rather than stored, it stays correct if the bone is
rotated afterwards. A bone with no recorded orientation (for example, a bone added later) is used as is.
"""

from collections.abc import Iterable, Mapping
from math import degrees

import bpy
from bpy.types import Armature, Bone, EditBone, Object, PoseBone
from mathutils import Matrix, Quaternion, Vector

bone_orientation_items = (
    ('ORIGINAL', 'Original', 'Keep the orientation of the bones as they are stored in the PSK file'),
    (
        'ALIGN_TO_CHILDREN',
        'Align to Children',
        (
            'Each bone points at its main child, the one that best continues the chain from its parent, ignoring helper '
            'bones. Where the chain bends or the children are symmetric, it points between them.\n\n'
            'Warning: non-uniform scale keys in imported PSAs may not play back correctly on re-oriented bones'
        ),
    ),
)

bone_length_mode_items = (
    ('AUTOMATIC', 'Automatic', 'Short bones, sized to fit the skeleton'),
    (
        'PARENT',
        'Match Parent',
        (
            'Bones at the end of a chain are as long as their parent. Other bones with no child are short, sized to fit '
            'the skeleton'
        ),
    ),
    ('FIXED', 'Fixed', 'All of them use the bone length set below'),
)

# Best Continuation thresholds (see `_choose_targets`).
# Children whose subtrees reach less than this fraction of the farthest-reaching child's are helper bones (twist,
# volume, corrective...), which are never aimed at.
HELPER_REACH_RATIO = 0.25
# If no child is within this angle (in degrees) of the direction the chain was already travelling in, the chain bends
# at this bone, so the bone points at all of the (significant) children at once.
BEND_ANGLE = 60.0
# Children within this angle (in degrees) of the best-continuing child are treated as equally good.
CONTINUATION_TOLERANCE = 10.0
# Two heads closer than this are considered to be at the same position.
COINCIDENT_DISTANCE = 1e-3
# A bone is connected to its parent if its head is at least this close to the parent's tail.
CONNECT_DISTANCE = 1e-3
# The default length of leaf bones, as a fraction of the mean length of the bones that point at a child.
AUTOMATIC_LEAF_LENGTH_RATIO = 0.1

# Bones that are shorter than this are not able to exist in Blender.
MINIMUM_BONE_LENGTH = 1e-4

# Offsets this close to the identity are skipped, so that bones that haven't been re-oriented are never touched
# numerically.
_IDENTITY_EPSILON = 1e-10


def get_original_rotation(bone: Bone) -> Quaternion | None:
    """Returns the armature-space orientation the bone had when it was imported, or None if it wasn't recorded."""
    psk = getattr(bone, 'psk', None)
    if psk is None:
        return None
    rotation = Quaternion(tuple(psk.original_rotation))
    if rotation.magnitude < 0.5:
        return None
    return rotation.normalized()


# A bone whose head is further than this from where it was imported is considered to have been moved.
DISPLACED_HEAD_DISTANCE = 1e-3


def is_head_displaced(bone: Bone) -> bool:
    """Returns True if the head of the bone has been moved since it was imported."""
    if get_original_rotation(bone) is None:
        # Nothing was recorded for this bone (e.g., it was added later).
        return False
    return (bone.head_local - Vector(bone.psk.original_head)).length > DISPLACED_HEAD_DISTANCE


def get_rotation_offset(bone: Bone) -> Quaternion:
    """Returns the rotation that takes the bone's Blender frame to its PSK frame."""
    original_rotation = get_original_rotation(bone)
    if original_rotation is None:
        return Quaternion()
    offset = bone.matrix_local.to_quaternion().inverted() @ original_rotation
    offset.normalize()
    if offset.w < 0.0:
        # q and -q are the same rotation.
        offset.negate()
    return offset


def is_identity_rotation(rotation: Quaternion) -> bool:
    return 1.0 - abs(rotation.w) < _IDENTITY_EPSILON


def get_rotation_offset_matrix(bone: Bone) -> Matrix | None:
    """Returns the rotation offset of the bone (see `get_rotation_offset`) as a 4x4 matrix, or None if it is identity."""
    offset = get_rotation_offset(bone)
    return None if is_identity_rotation(offset) else offset.to_matrix().to_4x4()


def apply_offset_matrix(matrix: Matrix, offset_matrix: Matrix | None) -> Matrix:
    """Returns the matrix with the offset from `get_rotation_offset_matrix` applied."""
    return matrix.copy() if offset_matrix is None else matrix @ offset_matrix


def _apply_offset(matrix: Matrix, bone: Bone) -> Matrix:
    """Returns the matrix with the frame of the bone swapped for its PSK frame."""
    return apply_offset_matrix(matrix, get_rotation_offset_matrix(bone))


def get_psx_bone_matrix_local(bone: Bone) -> Matrix:
    """Returns the armature-space rest matrix of the bone, in its PSK frame."""
    return _apply_offset(bone.matrix_local, bone)


def get_psx_pose_matrix(pose_bone: PoseBone) -> Matrix:
    """Returns the armature-space pose matrix of the pose bone, in its PSK frame."""
    return _apply_offset(pose_bone.matrix, pose_bone.bone)


def get_psx_relative_matrix_local(bone: Bone) -> Matrix:
    """Returns the rest matrix of the bone relative to its parent (armature space for a root), in the PSK frame."""
    matrix = get_psx_bone_matrix_local(bone)
    if bone.parent is None:
        return matrix
    return get_psx_bone_matrix_local(bone.parent).inverted_safe() @ matrix


def get_psx_relative_pose_matrix(pose_bone: PoseBone) -> Matrix:
    """Returns the pose matrix of the pose bone relative to its parent (armature space for a root), in the PSK frame."""
    matrix = get_psx_pose_matrix(pose_bone)
    if pose_bone.parent is None:
        return matrix
    return get_psx_pose_matrix(pose_bone.parent).inverted_safe() @ matrix


def capture_psk_rotations(armature_data: Armature) -> dict[str, Quaternion]:
    """
    Returns the armature-space PSK-frame rotation of every bone, by name.
    Must be called in edit mode.
    """
    rotations: dict[str, Quaternion] = {}
    for edit_bone in armature_data.edit_bones:
        # Edit bones don't expose registered properties, but the bone of the same name does.
        bone = armature_data.bones.get(edit_bone.name)
        original_rotation = None if bone is None else get_original_rotation(bone)
        rotations[edit_bone.name] = edit_bone.matrix.to_quaternion() if original_rotation is None else original_rotation
    return rotations


def _get_depth(edit_bone: EditBone) -> int:
    depth = 0
    parent = edit_bone.parent
    while parent is not None:
        depth += 1
        parent = parent.parent
    return depth


def _get_chain_depths(edit_bones: list[EditBone]) -> dict[str, int]:
    """The number of bones in the longest chain that starts at each bone (including the bone itself)."""
    depths: dict[str, int] = {}
    # Children are always deeper than their parents, so going from the deepest bones up means that every child is
    # already known by the time its parent is visited.
    for edit_bone in sorted(edit_bones, key=_get_depth, reverse=True):
        depths[edit_bone.name] = 1 + max((depths[x.name] for x in edit_bone.children), default=0)
    return depths


def _get_descendants(edit_bone: EditBone) -> Iterable[EditBone]:
    for child in edit_bone.children:
        yield child
        yield from _get_descendants(child)


def _get_reference_direction(edit_bone: EditBone) -> Vector | None:
    """
    The direction the chain was travelling in when it arrived at the bone: from the nearest ancestor whose head is not
    at the same position as the bone's head, to the bone's head. None if there is no such ancestor.
    """
    parent = edit_bone.parent
    while parent is not None:
        direction = edit_bone.head - parent.head
        if direction.length > COINCIDENT_DISTANCE:
            return direction
        parent = parent.parent
    return None


def _choose_targets(edit_bone: EditBone, chain_depths: Mapping[str, int]) -> tuple[Vector, float] | None:
    """
    Best Continuation. Chooses where the bone points, returning the direction (not normalized) and the length of the bone.
    Returns None if the bone has no children to point at.

    1. Children that are at the same position as the bone are ignored (they say nothing about a direction).
    2. Helper children (twist, volume, corrective bones...) are ignored: those whose subtrees reach less than a quarter
       as far as the biggest child's (a leaf bone reaches nowhere). This leaves the "real" joints.
    3. The reference direction is the direction the chain was travelling in when it arrived at the bone. The child that
       best continues it wins, along with any child within 10 degrees of it, which are averaged. That keeps symmetric
       pairs (e.g., brows) symmetric.
    4. If even the best child is more than 60 degrees off, the chain bends here (shoulders, hips, a pelvis between two
       thighs...), so the bone points at the average of all the remaining children.
    5. Bones with no reference direction (roots) use the children with the deepest chains.
    6. The bone points along the average direction but reaches the farthest chosen child, so that collinear twist bones
       don't make it stop halfway to the next joint.
    """
    head = edit_bone.head
    children = [
        x for x in edit_bone.children if (x.head - head).length >= max(COINCIDENT_DISTANCE, MINIMUM_BONE_LENGTH)
    ]
    if len(children) == 0:
        return None

    if len(children) > 1:
        # How far each child's own subtree reaches (measured from the child, so that a lone leaf bone that happens to be
        # far away, like a weapon point at the origin, doesn't count as a big subtree).
        reaches = {
            child.name: max((x.head - child.head).length for x in (child, *_get_descendants(child)))
            for child in children
        }
        farthest = max(reaches.values())
        children = [x for x in children if reaches[x.name] >= HELPER_REACH_RATIO * farthest]

    if len(children) > 1:
        reference = _get_reference_direction(edit_bone)
        if reference is None:
            deepest = max(chain_depths[x.name] for x in children)
            children = [x for x in children if chain_depths[x.name] == deepest]
        else:
            angles = {x.name: degrees(reference.angle(x.head - head, 0.0)) for x in children}
            best = min(angles.values())
            if best <= BEND_ANGLE:
                children = [x for x in children if angles[x.name] <= best + CONTINUATION_TOLERANCE]

    target = sum((x.head for x in children), Vector()) / len(children)
    direction = target - head
    if direction.length < MINIMUM_BONE_LENGTH:
        # The children cancel each other out (they are on opposite sides of the bone), so just use the first.
        direction = children[0].head - head
    length = max(max((x.head - head).dot(direction.normalized()) for x in children), MINIMUM_BONE_LENGTH)
    return direction, length


def _orient_to_frame(edit_bone: EditBone, rotation: Quaternion, length: float):
    """Points the bone along the Y axis of the frame, keeping its Z axis as close to the frame's as possible."""
    edit_bone.tail = edit_bone.head + (rotation @ Vector((0.0, 1.0, 0.0))) * length
    edit_bone.align_roll(rotation @ Vector((0.0, 0.0, 1.0)))


def reorient_edit_bones(
    armature_data: Armature,
    psk_rotations: Mapping[str, Quaternion],
    leaf_length: float | None = None,
    leaf_length_mode: str = 'AUTOMATIC',
    should_connect_bones: bool = False,
):
    """
    Re-orients the edit bones so that they point at their children. Heads are never moved.
    Must be called in edit mode.

    @param psk_rotations: The armature-space PSK-frame rotation of every bone, by name (see `capture_psk_rotations`).
    Used to keep the roll of the bones as close to the PSK frame as possible, and to orient bones that have no
    meaningful direction of their own.
    @param leaf_length: The default length of bones that don't point at a child. If None, the bone's current length is
    kept.
    @param leaf_length_mode: How long the bones that don't point at a child are. 'FIXED' uses `leaf_length`.
    'AUTOMATIC' uses a tenth of the mean length of the bones that point at a child (`leaf_length` is only used if
    there are no such bones). 'PARENT' is the same, except that the bones at the end of a chain (the only child of
    their parent) use the (final) length of their parent.
    @param should_connect_bones: Connect the bones whose heads end up at the tail of their parent.
    """
    edit_bones = list(armature_data.edit_bones)
    chain_depths = _get_chain_depths(edit_bones)

    # The tail of every bone, in armature space.
    tails: dict[str, Vector] = {}

    for edit_bone in edit_bones:
        targets = _choose_targets(edit_bone, chain_depths)
        if targets is None:
            continue
        direction, length = targets
        direction = direction.normalized()
        tails[edit_bone.name] = edit_bone.head + direction * length

    default_length = leaf_length
    if leaf_length_mode != 'FIXED' and len(tails) > 0:
        lengths = [(tails[x.name] - x.head).length for x in edit_bones if x.name in tails]
        default_length = AUTOMATIC_LEAF_LENGTH_RATIO * sum(lengths) / len(lengths)

    # Bones with no usable children continue in the direction of their parent. Process the parents first, so that the
    # direction of the parent is already known.
    for edit_bone in sorted(edit_bones, key=_get_depth):
        if edit_bone.name in tails:
            continue
        length = default_length if default_length is not None else edit_bone.length
        direction = None
        parent = edit_bone.parent
        if parent is not None and parent.name in tails:
            if leaf_length_mode == 'PARENT' and len(parent.children) == 1:
                # This bone is the end of a chain. The parent has already been processed, so its length is final.
                length = (tails[parent.name] - parent.head).length
            direction = (tails[parent.name] - parent.head).normalized()
        length = max(length, MINIMUM_BONE_LENGTH)
        if direction is None:
            direction = (psk_rotations[edit_bone.name] @ Vector((0.0, 1.0, 0.0))).normalized()
        tails[edit_bone.name] = edit_bone.head + direction * length

    for edit_bone in edit_bones:
        edit_bone.tail = tails[edit_bone.name]
        # Keep the Z axis of the bone as close to the Z axis of the PSK frame as possible.
        edit_bone.align_roll(psk_rotations[edit_bone.name] @ Vector((0.0, 0.0, 1.0)))

    if should_connect_bones:
        # This is only done once every bone has its final tail, since the tail of the parent drags connected children.
        # The head only moves by (at most) the distance that was used to detect the connection.
        for edit_bone in edit_bones:
            parent = edit_bone.parent
            if parent is not None and (edit_bone.head - parent.tail).length <= CONNECT_DISTANCE:
                edit_bone.use_connect = True


def store_original_transforms(armature_data: Armature, psk_rotations: Mapping[str, Quaternion]):
    """
    Stores the given PSK-frame rotation and the current head position of every bone, so that the original pose can be
    restored later and PSK/PSA exports can keep using the original orientation.
    Must be called in object mode (the properties are discarded when leaving edit mode otherwise).
    """
    for bone in armature_data.bones:
        psk_rotation = psk_rotations.get(bone.name)
        if psk_rotation is None:
            continue
        bone.psk.original_rotation = (psk_rotation.w, psk_rotation.x, psk_rotation.y, psk_rotation.z)
        bone.psk.original_head = tuple(bone.head_local)


def restore_edit_bones(
    armature_data: Armature,
    names: Iterable[str],
    psk_rotations: Mapping[str, Quaternion],
    should_restore_position: bool = True,
    length: float | None = None,
):
    """
    Restores the named edit bones to their original orientation (their PSK frame) and, optionally, their original
    head position. Must be called in edit mode.

    @param psk_rotations: The armature-space PSK-frame rotation of every bone, by name (see `capture_psk_rotations`).
    @param length: The length of the restored bones. If None, the bones keep their current length.
    """
    names = set(names)
    edit_bones = armature_data.edit_bones

    # Moving the head or the tail of a bone also moves its connected neighbours, so disconnect them. Their heads are
    # left where they are.
    for edit_bone in edit_bones:
        if edit_bone.name in names:
            edit_bone.use_connect = False
            for child in edit_bone.children:
                child.use_connect = False

    for name in names:
        edit_bone = edit_bones[name]
        psk_rotation = psk_rotations[name]
        bone_length = max(edit_bone.length if length is None else length, MINIMUM_BONE_LENGTH)
        if should_restore_position:
            edit_bone.head = Vector(armature_data.bones[name].psk.original_head)
        _orient_to_frame(edit_bone, psk_rotation, bone_length)


def get_selected_bone_names(armature_object: Object) -> list[str]:
    """Returns the names of the selected bones of the armature (in either edit mode or pose mode)."""
    armature_data: Armature = armature_object.data  # type: ignore[assignment]
    if armature_object.mode == 'EDIT':
        return [x.name for x in armature_data.edit_bones if x.select]
    # Selection lives on the pose bones when not in edit mode.
    return [x.name for x in armature_object.pose.bones if x.select]


def restore_armature(
    armature_object: Object,
    names: Iterable[str],
    should_restore_position: bool = True,
    length: float | None = None,
) -> int:
    """
    Restores the named bones of an armature object to their original orientation (and, optionally, position).
    Bones that have no recorded original orientation (e.g., bones that were added later) are skipped.
    The bones are exported in the same PSK frame as before, so exports are unaffected.
    Returns the number of bones that were restored.
    """
    armature_data: Armature = armature_object.data  # type: ignore[assignment]
    names = [x for x in names if x in armature_data.bones and get_original_rotation(armature_data.bones[x]) is not None]
    if len(names) == 0:
        return 0

    view_layer = bpy.context.view_layer
    assert view_layer
    previous_active_object = view_layer.objects.active
    previous_mode = armature_object.mode

    view_layer.objects.active = armature_object
    if previous_mode != 'EDIT':
        bpy.ops.object.mode_set(mode='EDIT')
    try:
        psk_rotations = capture_psk_rotations(armature_data)
        restore_edit_bones(armature_data, names, psk_rotations, should_restore_position, length)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
        if previous_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=previous_mode)
        view_layer.objects.active = previous_active_object
    return len(names)
