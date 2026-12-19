from collections import Counter
from collections.abc import Iterable
from typing import cast as typing_cast

import bpy
from bpy.types import (
    AnimData,
    Armature,
    ArmatureModifier,
    Collection,
    Context,
    Material,
    Object,
    PropertyGroup,
    SpaceProperties,
)
from mathutils import Matrix, Vector
from mathutils import Quaternion as BpyQuaternion
from psk_psa_py.shared.data import PsxBone, Quaternion, Vector3

from ..shared.bone_orientation import get_psx_bone_matrix_local, get_psx_relative_matrix_local
from ..shared.types import BpyCollectionProperty, PSX_PG_bone_collection_list_item


def rgb_to_srgb(c: float) -> float:
    if c > 0.0031308:
        return 1.055 * (pow(c, (1.0 / 2.4))) - 0.055
    return 12.92 * c


def get_nla_strips_in_frame_range(animation_data: AnimData, frame_min: float, frame_max: float):
    for nla_track in animation_data.nla_tracks:
        if nla_track.mute:
            continue
        for strip in nla_track.strips:
            if (
                (strip.frame_start < frame_min and strip.frame_end > frame_max)
                or (frame_min <= strip.frame_start < frame_max)
                or (frame_min < strip.frame_end <= frame_max)
            ):
                yield strip


def populate_bone_collection_list(
    bone_collection_list: BpyCollectionProperty[PSX_PG_bone_collection_list_item],
    armature_objects: Iterable[Object],
    primary_key: str = 'OBJECT',
    should_select_all_when_none_selected: bool = True,
):
    """
    Updates the bone collection list.

    Selection is preserved between updates unless none of the collections were previously selected, in which case all
    collections are selected by default (unless `should_select_all_when_none_selected` is False). Selection is tracked per armature, so selecting a collection in one armature
    does not select a collection with the same name in another armature. If an armature was not previously in the
    list, its collections start out unselected.

    The primary key is used to determine how to group the armature objects. For example, if the primary key is
    'DATA', then all bone collections with the same armature data-block will be under one entry.

    :param bone_collection_list: The list to update.
    :param armature_objects: The armature objects to populate the collection with.
    :param primary_key: The primary key to use for the collection (one of 'OBJECT' or 'DATA').
    :param should_select_all_when_none_selected: Whether to select every collection when none were selected before.
    :return: None
    """
    if primary_key not in ('OBJECT', 'DATA'):
        assert False, f'Invalid primary key: {primary_key}'

    if not armature_objects:
        return

    has_selected_collections = (
        any(g.is_selected for g in bone_collection_list) or not should_select_all_when_none_selected
    )

    # Preserve the selection state before clearing the list. Collections are identified by name (the index can change
    # if collections are added or removed). The unassigned collection is identified by its index (-1) instead, to cover
    # the edge case where there is an actual collection named 'Unassigned'.
    # The selection state is recorded per armature object and per armature data-block, so that it carries over when
    # the primary key changes (e.g., when switching to or from the 'Active Action' sequence source).
    def get_collection_key(item) -> str | None:
        return None if item.index == -1 else item.name

    selection_by_object: dict[tuple[str, str | None], bool] = {}
    selection_by_data: dict[tuple[str, str | None], bool] = {}
    previous_armature_object_names: set[str] = set()
    for g in bone_collection_list:
        selection_by_object[(g.armature_object_name, get_collection_key(g))] = g.is_selected
        selection_by_data.setdefault((g.armature_data_name, get_collection_key(g)), g.is_selected)
        previous_armature_object_names.add(g.armature_object_name)

    def get_is_selected(item) -> bool:
        if not has_selected_collections:
            return True
        key = get_collection_key(item)
        if item.armature_object_name in previous_armature_object_names:
            return selection_by_object.get((item.armature_object_name, key), False)
        # This armature object was not in the list before (e.g., the list was previously keyed by data-block), so fall
        # back to the selection of the armature data-block.
        return selection_by_data.get((item.armature_data_name, key), False)

    bone_collection_list.clear()

    unique_armature_data = set()

    for armature_object in armature_objects:
        armature_data = typing_cast(Armature, armature_object.data)

        if armature_data is None:
            continue

        if primary_key == 'DATA':
            if armature_data in unique_armature_data:
                # Skip this armature since we have already added an entry for it and we are using the data as the key.
                continue
            unique_armature_data.add(armature_data)

        unassigned_bone_count = sum(map(lambda bone: 1 if len(bone.collections) == 0 else 0, armature_data.bones))

        if unassigned_bone_count > 0:
            item = bone_collection_list.add()
            item.armature_object_name = armature_object.name
            item.armature_data_name = armature_data.name if armature_data else ''
            item.name = 'Unassigned'
            item.index = -1
            # Count the number of bones without an assigned bone collection
            item.count = unassigned_bone_count
            item.is_selected = get_is_selected(item)

        for bone_collection_index, bone_collection in enumerate(armature_data.collections_all):
            item = bone_collection_list.add()
            item.armature_object_name = armature_object.name
            item.armature_data_name = armature_data.name if armature_data else ''
            item.name = bone_collection.name
            item.index = bone_collection_index
            item.count = len(bone_collection.bones)
            item.is_selected = get_is_selected(item)


def refresh_bone_collection_list(
    bone_collection_list: BpyCollectionProperty[PSX_PG_bone_collection_list_item],
    armature_objects: Iterable[Object],
    primary_key: str = 'OBJECT',
):
    """
    Updates the bone collection list just before an export, so that it matches the armatures as they are now.

    The list is only updated when it is shown, or when its refresh button is pressed, so it can be out of date: an
    armature object may have been renamed, or its bone collections renamed, added, removed or reordered. The selection
    carries over by name (see `populate_bone_collection_list`), and nothing is selected that was not selected before.
    """
    populate_bone_collection_list(
        bone_collection_list, armature_objects, primary_key, should_select_all_when_none_selected=False
    )


def get_export_bone_names(
    armature_object: Object, bone_filter_mode: str, bone_collection_indices: Iterable[int]
) -> list[str]:
    """
    Returns a sorted list of bone indices that should be exported for the given bone filter mode and bone collections.

    Note that the ancestors of bones within the bone collections will also be present in the returned list.

    :param armature_object: Blender object with type `'ARMATURE'`
    :param bone_filter_mode: One of `['ALL', 'BONE_COLLECTIONS']`
    :param bone_collection_indices: A list of bone collection indices to export.
    :return: A sorted list of bone indices that should be exported.
    """
    if armature_object is None or armature_object.type != 'ARMATURE':
        raise ValueError('An armature object must be supplied')

    armature_data = typing_cast(Armature, armature_object.data)
    bones = armature_data.bones
    bone_names = [x.name for x in bones]

    # Get a list of the bone indices that we are explicitly including.
    bone_index_stack = []
    is_exporting_unassigned_bone_collections = -1 in bone_collection_indices
    bone_collections = list(armature_data.collections_all)

    for bone_index, bone in enumerate(bones):
        # Check if this bone is in any of the collections in the bone collection indices list.
        this_bone_collection_indices = set(bone_collections.index(x) for x in bone.collections)
        is_in_exported_bone_collections = (
            len(set(bone_collection_indices).intersection(this_bone_collection_indices)) > 0
        )

        if (
            bone_filter_mode == 'ALL'
            or (len(bone.collections) == 0 and is_exporting_unassigned_bone_collections)
            or is_in_exported_bone_collections
        ):
            bone_index_stack.append((bone_index, None))

    # For each bone that is explicitly being added, recursively walk up the hierarchy and ensure that all of
    # those ancestor bone indices are also in the list.
    bone_indices = dict()
    while len(bone_index_stack) > 0:
        bone_index, instigator_bone_index = bone_index_stack.pop()
        bone = bones[bone_index]
        if bone.parent is not None:
            parent_bone_index = bone_names.index(bone.parent.name)
            if parent_bone_index not in bone_indices:
                bone_index_stack.append((parent_bone_index, bone_index))
        bone_indices[bone_index] = instigator_bone_index

    # Sort the bone index list in-place.
    bone_indices = [(x[0], x[1]) for x in bone_indices.items()]
    bone_indices.sort(key=lambda x: x[0])

    # Split out the bone indices and the instigator bone names into separate lists.
    # We use the bone names for the return values because the bone name is a more universal way of referencing them.
    # For example, users of this function may modify bone lists, which would invalidate the indices and require an
    # index mapping scheme to resolve it. Using strings is more comfy and results in less code downstream.
    bone_names = [bones[x[0]].name for x in bone_indices]

    return bone_names


def is_bdk_addon_loaded() -> bool:
    return 'bdk' in dir(bpy.ops)


# The encoding used for names (bones, sequences, materials etc.) in PSK and PSA files.
PSX_NAME_ENCODING = 'latin-1'


def trim_name(name: str, should_trim_whitespace: bool) -> str:
    """Removes leading and trailing whitespace from the name, if requested."""
    return name.strip() if should_trim_whitespace else name


def decode_psx_name(name: bytes, should_trim_whitespace: bool = False) -> str:
    """Decodes a name read from a PSK or PSA file, optionally removing leading and trailing whitespace."""
    return trim_name(name.decode(PSX_NAME_ENCODING), should_trim_whitespace)


def encode_psx_name(name: str) -> bytes:
    """Encodes a name to be written to a PSK or PSA file."""
    try:
        return name.encode(PSX_NAME_ENCODING)
    except UnicodeEncodeError as e:
        raise RuntimeError(
            f'The string "{name}" contains characters that cannot be encoded in the Latin-1 (ISO-8859-1) codepage'
        ) from e


def get_psx_names(raw_names: Iterable[bytes], should_trim_whitespace: bool, kind: str) -> list[str]:
    """
    Decodes names read from a PSK or PSA file, optionally removing leading and trailing whitespace.

    Raises a RuntimeError if trimming whitespace makes distinct names identical (e.g., 'Spine' and 'Spine ').
    Names that were already identical in the file are left alone, since trimming isn't what caused the clash.
    """
    raw_names = list(raw_names)
    names = [decode_psx_name(x, should_trim_whitespace) for x in raw_names]
    if should_trim_whitespace:
        distinct_raw_names = dict.fromkeys(raw_names)
        raise_if_duplicate_names(
            (decode_psx_name(x, should_trim_whitespace) for x in distinct_raw_names), kind, should_trim_whitespace
        )
    return names


def raise_if_duplicate_names(names: Iterable[str], kind: str, should_trim_whitespace: bool) -> None:
    """
    Raises a RuntimeError if any of the names appear more than once.

    :param names: The names to check.
    :param kind: What the names are of, for the error message (e.g., 'bone' or 'sequence').
    :param should_trim_whitespace: Whether the names had whitespace trimmed, for the error message.
    """
    name_counts = Counter(names)
    duplicate_names = [name for name, count in name_counts.items() if count > 1]
    if not duplicate_names:
        return
    message = f'{kind.capitalize()} names must be unique. Found duplicate {kind} names: '
    message += ', '.join(f'"{name}"' for name in duplicate_names)
    if should_trim_whitespace:
        message += '.\nIf the names only clash after trimming whitespace, disable "Trim Whitespace" under Advanced.'
    raise RuntimeError(message)


def create_psx_bones_from_blender_bones(
    bones: list[bpy.types.Bone],
    armature_object_matrix_world: Matrix,
    should_trim_whitespace: bool = False,
) -> list[PsxBone]:
    """
    Creates PSX bones from the given Blender bones.

    The bones are in world space based on the armature object's world matrix.
    If `should_trim_whitespace` is True, leading and trailing whitespace is removed from the bone names.
    """
    # Apply the scale of the armature object to the bone location.
    _, _, armature_object_scale = armature_object_matrix_world.decompose()

    psx_bones: list[PsxBone] = []
    for bone in bones:
        psx_bone = PsxBone()
        psx_bone.name = encode_psx_name(trim_name(bone.name, should_trim_whitespace))

        if bone.parent is not None:
            try:
                parent_index = bones.index(bone.parent)
                psx_bone.parent_index = parent_index
                psx_bones[parent_index].children_count += 1
            except ValueError:
                pass

        # The bones are exported in their PSK frame (which differs from the Blender frame if the bone was re-oriented).
        relative_matrix = get_psx_relative_matrix_local(bone)

        if bone.parent is not None:
            # Child bones store their location relative to the parent bone, and the conjugate of their rotation
            # relative to the parent bone. The location is scaled by the armature object's scale.
            rotation = relative_matrix.to_quaternion().conjugated()
            location = relative_matrix.to_translation()
            location.x *= armature_object_scale.x
            location.y *= armature_object_scale.y
            location.z *= armature_object_scale.z
        else:
            # Root bones store their world-space location and rotation (which is not conjugated). The world matrix
            # already includes the armature object's scale.
            location = armature_object_matrix_world @ relative_matrix.to_translation()
            rotation = armature_object_matrix_world.to_quaternion() @ relative_matrix.to_quaternion()

        # Copy the calculated location and rotation to the bone.
        psx_bone.location = convert_vector_to_vector3(location)
        psx_bone.rotation = convert_bpy_quaternion_to_psx_quaternion(rotation)

        psx_bones.append(psx_bone)

    return psx_bones


class PsxBoneResult:
    def __init__(self, psx_bone: PsxBone, armature_object: Object | None, bone_name: str | None = None) -> None:
        self.psx_bone: PsxBone = psx_bone
        self.armature_object: Object | None = armature_object
        # The name of the Blender bone. This can differ from the PSX bone's name (e.g., if whitespace was trimmed), so
        # use this to look up the bone in the armature.
        self.bone_name: str | None = bone_name


class PsxBoneCreateResult:
    def __init__(
        self,
        bones: list[PsxBoneResult],  # List of tuples of (psx_bone, armature_object)
        armature_object_root_bone_indices: dict[Object, int],
        armature_object_bone_names: dict[Object, list[str]],
    ):
        self.bones = bones
        self.armature_object_root_bone_indices = armature_object_root_bone_indices
        self.armature_object_bone_names = armature_object_bone_names


def convert_vector_to_vector3(vector: Vector) -> Vector3:
    """
    Convert a Blender mathutils.Vector to a psk_psa_py Vector3.
    """
    vector3 = Vector3()
    vector3.x = vector.x
    vector3.y = vector.y
    vector3.z = vector.z
    return vector3


def convert_bpy_quaternion_to_psx_quaternion(quaternion: BpyQuaternion) -> Quaternion:
    """
    Convert a Blender mathutils.Quaternion to a psk_psa_py Quaternion.
    """
    psx_quaternion = Quaternion()
    psx_quaternion.x = quaternion.x
    psx_quaternion.y = quaternion.y
    psx_quaternion.z = quaternion.z
    psx_quaternion.w = quaternion.w
    return psx_quaternion


class PsxBoneCollection:
    """
    Stores the armature's object name, data-block name and bone collection index.
    """

    def __init__(self, armature_object_name: str, armature_data_name: str, index: int):
        self.armature_object_name = armature_object_name
        self.armature_data_name = armature_data_name
        self.index = index


class ObjectNode:
    def __init__(self, obj: Object):
        self.object = obj
        self.parent: ObjectNode | None = None
        self.children: list[ObjectNode] = []

    @property
    def root(self):
        """
        Gets the root in the object hierarchy. This can return itself if this node has no parent.
        """
        n = self
        while n.parent is not None:
            n = n.parent
        return n


class ObjectTree:
    """
    A tree of the armature objects based on their hierarchy.
    """

    def __init__(self, objects: Iterable[Object]):
        self.root_nodes: list[ObjectNode] = []
        object_node_map: dict[Object, ObjectNode] = {x: ObjectNode(x) for x in objects}

        for obj, object_node in object_node_map.items():
            if obj.parent in object_node_map:
                parent_node = object_node_map[obj.parent]
                object_node.parent = parent_node
                parent_node.children.append(object_node)
            else:
                self.root_nodes.append(object_node)

    def __iter__(self):
        """
        An depth-first iterator over the armature tree.
        """
        node_stack = [] + self.root_nodes
        while node_stack:
            node = node_stack.pop()
            yield node
            node_stack = node.children + node_stack

    def objects_iterator(self):
        for node in self:
            yield node.object

    def dump(self):
        # Print out the hierarchy of armature objects for debugging using the root nodes, with indentation to show parent-child relationships.
        for root_node in self.root_nodes:

            def print_object_node(node: ObjectNode, indent: int = 0):
                print(' ' * indent + f'- {node.object.name}')
                for child_node in node.children:
                    print_object_node(child_node, indent + 2)

            print_object_node(root_node)


def create_psx_bones(
    armature_objects: list[Object],
    export_space: str = 'WORLD',
    forward_axis: str = 'X',
    up_axis: str = 'Z',
    scale: float = 1.0,
    bone_filter_mode: str = 'ALL',
    bone_collection_indices: list[PsxBoneCollection] | None = None,
    bone_collection_primary_key: str = 'OBJECT',
    should_trim_whitespace: bool = False,
) -> PsxBoneCreateResult:
    """
    Creates a list of PSX bones from the given armature objects and options.
    If `should_trim_whitespace` is True, leading and trailing whitespace is removed from the PSX bone names. The
    original Blender bone names remain available through `PsxBoneResult.bone_name`.
    This function will throw a RuntimeError if multiple armature objects are passed in and the export space is not WORLD.
    It will also throw a RuntimeError if the bone names are not unique when compared case-insensitively.
    """
    if bone_collection_indices is None:
        bone_collection_indices = []

    # Store the bone names to be exported for each armature object.
    armature_object_bone_names: dict[Object, list[str]] = dict()
    for armature_object in armature_objects:
        armature_bone_collection_indices: list[int] = []
        match bone_collection_primary_key:
            case 'OBJECT':
                armature_bone_collection_indices.extend(
                    [x.index for x in bone_collection_indices if x.armature_object_name == armature_object.name]
                )
            case 'DATA':
                armature_bone_collection_indices.extend(
                    [
                        x.index
                        for x in bone_collection_indices
                        if armature_object.data and x.armature_data_name == armature_object.data.name
                    ]
                )
            case _:
                assert False, f'Invalid primary key: {bone_collection_primary_key}'
        bone_names = get_export_bone_names(armature_object, bone_filter_mode, armature_bone_collection_indices)
        armature_object_bone_names[armature_object] = bone_names

    # Armatures that have no bones to export (e.g., because of the bone collection filter) are left out of the skeleton
    # entirely, so that they neither count as root armatures nor break the chain of attached armatures.
    armature_tree = ObjectTree(x for x in armature_objects if armature_object_bone_names[x])

    if len(armature_tree.root_nodes) >= 2:
        root_bone_names = []
        for root_node in armature_tree.root_nodes:
            root_bone_names.append(root_node.object.name)
        raise RuntimeError(
            f'Multiple root armature objects were found: {root_bone_names}.\n'
            'Only one root armature object is allowed.\n'
            'To use multiple armature objects, parent them to one another in a hierarchy using Bone parenting.'
        )

    # Process the armatures in hierarchy order, so that the first bone is the root of the skeleton and every armature
    # comes after the armature that it is attached to.
    armature_objects = list(armature_tree.objects_iterator())

    # TODO: confirm this to be working with non-bone parented armature hierarchies.

    total_bone_count = 0
    for armature_object in filter(lambda x: x.data is not None, armature_objects):
        armature_data = typing_cast(Armature, armature_object.data)
        total_bone_count += len(armature_data.bones)

    # Store the index of the root bone for each armature object.
    # We will need this later to correctly assign vertex weights.
    armature_object_root_bone_indices: dict[Object | None, int] = dict()
    bones: list[PsxBoneResult] = []

    # Iterate through all the armature objects.
    for armature_object in armature_objects:
        bone_names = armature_object_bone_names[armature_object]
        armature_data = typing_cast(Armature, armature_object.data)
        armature_bones = [armature_data.bones[bone_name] for bone_name in bone_names]

        # Ensure that we don't have multiple root bones in this armature.
        root_bone_count = sum(1 for bone in armature_bones if bone.parent is None)
        if root_bone_count > 1:
            raise RuntimeError(
                f"Armature object '{armature_object.name}' has multiple root bones. "
                f'Only one root bone is allowed per armature.'
            )

        armature_psx_bones = create_psx_bones_from_blender_bones(
            bones=armature_bones,
            armature_object_matrix_world=armature_object.matrix_world,
            should_trim_whitespace=should_trim_whitespace,
        )

        if len(armature_psx_bones) == 0:
            continue

        # We have the bones in world space. If we are attaching this armature to a parent bone, we need to convert
        # the root bone to be relative to the target parent bone.
        if armature_object.parent in armature_objects:
            match armature_object.parent_type:
                case 'BONE':
                    # Parent to a bone in the parent armature object.
                    # We just need to get the world-space location of each of the bones and get the relative pose, then
                    # assign that location and rotation to the root bone.
                    parent_bone_name = armature_object.parent_bone

                    if parent_bone_name == '':
                        raise RuntimeError(
                            f"Armature object '{armature_object.name}' is parented to a bone but no parent bone name is specified."
                        )

                    parent_armature_data = typing_cast(Armature, armature_object.parent.data)
                    if parent_armature_data is None:
                        raise RuntimeError(f"Parent object '{armature_object.parent.name}' is not an armature.")
                    try:
                        parent_bone = parent_armature_data.bones[parent_bone_name]
                    except KeyError:
                        raise RuntimeError(
                            f"Bone '{parent_bone_name}' could not be found in armature '{armature_object.parent.name}'."
                        )

                    parent_bone_world_matrix = armature_object.parent.matrix_world @ get_psx_bone_matrix_local(
                        parent_bone
                    )
                    parent_bone_world_location, parent_bone_world_rotation, _ = parent_bone_world_matrix.decompose()

                    # Convert the root bone location to be relative to the parent bone.
                    root_bone = armature_psx_bones[0]
                    root_bone_location = Vector((root_bone.location.x, root_bone.location.y, root_bone.location.z))
                    relative_location = parent_bone_world_rotation.inverted() @ (
                        root_bone_location - parent_bone_world_location
                    )
                    root_bone.location = convert_vector_to_vector3(relative_location)
                    # Convert the root bone rotation to be relative to the parent bone. The root bone is now a child
                    # bone, so it stores the conjugate of its relative rotation, like every other child bone.
                    root_bone_rotation = BpyQuaternion(
                        (root_bone.rotation.w, root_bone.rotation.x, root_bone.rotation.y, root_bone.rotation.z)
                    )
                    relative_rotation = parent_bone_world_rotation.inverted() @ root_bone_rotation
                    root_bone.rotation = convert_bpy_quaternion_to_psx_quaternion(relative_rotation.conjugated())
                case _:
                    raise RuntimeError(
                        f'Unhandled parent type ({armature_object.parent_type}) for object {armature_object.name}.\n'
                        f"Parent type must be 'Bone'."
                    )

        # If we are appending these bones to an existing list of bones, we need to adjust the parent indices for
        # all the non-root bones.
        if len(bones) > 0:
            parent_index_offset = len(bones)
            for bone in armature_psx_bones[1:]:
                bone.parent_index += parent_index_offset

        armature_object_root_bone_indices[armature_object] = len(bones)

        bones.extend(
            PsxBoneResult(psx_bone, armature_object, bone.name)
            for psx_bone, bone in zip(armature_psx_bones, armature_bones, strict=True)
        )

    # Check that we have any bones to export at this point. If not, we can skip the rest of the processing.
    if len(bones) == 0:
        return PsxBoneCreateResult(
            bones=[],
            armature_object_root_bone_indices=armature_object_root_bone_indices,
            armature_object_bone_names=armature_object_bone_names,
        )

    # Check if any of the armatures are parented to one another.
    # If so, adjust the hierarchy as though they are part of the same armature object.
    # This will let us re-use rig components without destructively joining them.
    for armature_object in armature_objects:
        if armature_object.parent not in armature_objects:
            continue

        # This armature object is parented to another armature object that we are exporting.
        # First fetch the root bone indices for the two armature objects.
        root_bone_index = armature_object_root_bone_indices.get(armature_object, None)
        parent_root_bone_index = armature_object_root_bone_indices.get(armature_object.parent, None)

        if root_bone_index is None or parent_root_bone_index is None:
            raise RuntimeError(
                f"Could not find root bone index for armature object '{armature_object.name}' or its parent '{armature_object.parent.name}'.\n"
                'This likely means that one of the armatures does not have any bones that are being exported, which is not allowed when using armature parenting between multiple armatures.'
            )

        match armature_object.parent_type:
            case 'OBJECT':
                # Parent this armature's root bone to the root bone of the parent object.
                bones[root_bone_index].psx_bone.parent_index = parent_root_bone_index
            case 'BONE':
                # Parent this armature's root bone to the specified bone in the parent.
                new_parent_index = None
                for bone_index, bone in enumerate(bones):
                    if bone.bone_name == armature_object.parent_bone and bone.armature_object == armature_object.parent:
                        new_parent_index = bone_index
                        break
                if new_parent_index == None:
                    raise RuntimeError(
                        f"Bone '{armature_object.parent_bone}' could not be found in armature '{armature_object.parent.name}'."
                    )
                bones[root_bone_index].psx_bone.parent_index = new_parent_index
            case _:
                raise RuntimeError(
                    f'Unhandled parent type ({armature_object.parent_type}) for object {armature_object.name}.\n'
                    f"Parent type must be 'Object' or 'Bone'."
                )

    match export_space:
        case 'WORLD':
            # No action needed, bones are already in world space.
            pass
        case 'ARMATURE':
            # The bone is in world-space. We need to convert it to armature (object) space.
            # Get this from matrix_local.
            root_bone, root_bone_armature_object, root_bone_name = (
                bones[0].psx_bone,
                bones[0].armature_object,
                bones[0].bone_name,
            )
            if root_bone_armature_object is None:
                raise RuntimeError('Cannot export to Armature space when multiple armatures are being exported.')

            armature_data = typing_cast(Armature, root_bone_armature_object.data)
            # Use the bone's PSK frame, like every other bone (and like the PSA exporter does).
            matrix_local = get_psx_bone_matrix_local(armature_data.bones[root_bone_name])
            location, rotation, _ = matrix_local.decompose()
            # The space is relative to the location and rotation of the armature object, but not its scale, which is
            # kept, like it is for the other bones and the meshes.
            _, _, armature_object_scale = root_bone_armature_object.matrix_world.decompose()
            location = Matrix.Diagonal(armature_object_scale) @ location
            root_bone.location = convert_vector_to_vector3(location)
            root_bone.rotation = convert_bpy_quaternion_to_psx_quaternion(rotation)
        case 'ROOT':
            # Zero out the root bone transforms.
            root_bone = bones[0].psx_bone
            root_bone.location = Vector3.zero()
            root_bone.rotation = Quaternion.identity()
        case _:
            assert False, f'Invalid export space: {export_space}'

    # Check if there are bone name conflicts between armatures.
    bone_name_counts = Counter(decode_psx_name(bone.psx_bone.name).upper() for bone in bones)
    for bone_name, count in bone_name_counts.items():
        if count > 1:
            message = (
                f'Found {count} bones with the name "{bone_name}". '
                f'Bone names must be unique when compared case-insensitively.'
            )
            if should_trim_whitespace:
                message += (
                    '\nIf the names only clash after trimming whitespace, disable "Trim Whitespace" under Advanced.'
                )
            raise RuntimeError(message)

    # Apply the scale to the bone locations.
    for bone in bones:
        bone.psx_bone.location.x *= scale
        bone.psx_bone.location.y *= scale
        bone.psx_bone.location.z *= scale

    coordinate_system_matrix = get_coordinate_system_transform(forward_axis, up_axis)
    coordinate_system_default_rotation = coordinate_system_matrix.to_quaternion()

    # Apply the coordinate system transform to the root bone.
    root_psx_bone = bones[0].psx_bone
    # Get transform matrix from root bone location and rotation.
    root_bone_location = Vector((root_psx_bone.location.x, root_psx_bone.location.y, root_psx_bone.location.z))
    root_bone_rotation = BpyQuaternion(
        (root_psx_bone.rotation.w, root_psx_bone.rotation.x, root_psx_bone.rotation.y, root_psx_bone.rotation.z)
    )
    root_bone_matrix = Matrix.Translation(root_bone_location) @ root_bone_rotation.to_matrix().to_4x4()
    root_bone_matrix = coordinate_system_default_rotation.inverted().to_matrix().to_4x4() @ root_bone_matrix
    location, rotation, _ = root_bone_matrix.decompose()
    root_psx_bone.location = convert_vector_to_vector3(location)
    root_psx_bone.rotation = convert_bpy_quaternion_to_psx_quaternion(rotation)

    convert_bpy_quaternion_to_psx_quaternion(coordinate_system_default_rotation)

    return PsxBoneCreateResult(
        bones=bones,
        armature_object_root_bone_indices=armature_object_root_bone_indices,
        armature_object_bone_names=armature_object_bone_names,
    )


def get_vector_from_axis_identifier(axis_identifier: str) -> Vector:
    match axis_identifier:
        case 'X':
            return Vector((1.0, 0.0, 0.0))
        case 'Y':
            return Vector((0.0, 1.0, 0.0))
        case 'Z':
            return Vector((0.0, 0.0, 1.0))
        case '-X':
            return Vector((-1.0, 0.0, 0.0))
        case '-Y':
            return Vector((0.0, -1.0, 0.0))
        case '-Z':
            return Vector((0.0, 0.0, -1.0))
        case _:
            assert False, f'Invalid axis identifier: {axis_identifier}'


def get_coordinate_system_transform(forward_axis: str = 'X', up_axis: str = 'Z') -> Matrix:
    forward = get_vector_from_axis_identifier(forward_axis)
    up = get_vector_from_axis_identifier(up_axis)
    left = up.cross(forward)
    return Matrix(
        (
            (forward.x, forward.y, forward.z, 0.0),
            (left.x, left.y, left.z, 0.0),
            (up.x, up.y, up.z, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
    )


def get_armatures_for_mesh_objects(mesh_objects: Iterable[Object]):
    """
    Returns a generator of unique armature objects that are used by the given mesh objects.
    """
    armature_objects: set[Object] = set()
    for mesh_object in mesh_objects:
        armature_modifiers = [typing_cast(ArmatureModifier, x) for x in mesh_object.modifiers if x.type == 'ARMATURE']
        for armature_object in map(lambda x: x.object, armature_modifiers):
            if armature_object is not None:
                armature_objects.add(armature_object)
    yield from armature_objects


def get_collection_from_context(context: Context) -> Collection | None:
    if context.space_data is None or context.space_data.type != 'PROPERTIES':
        return None
    space_data = typing_cast(SpaceProperties, context.space_data)
    if space_data.use_pin_id:
        return typing_cast(Collection, space_data.pin_id)
    else:
        return context.collection


def get_collection_export_operator_from_context(context: Context) -> PropertyGroup | None:
    collection = get_collection_from_context(context)
    if collection is None or collection.active_exporter_index is None:
        return None
    if 0 > collection.active_exporter_index >= len(collection.exporters):
        return None
    exporter = collection.exporters[collection.active_exporter_index]
    return exporter.export_properties


from bpy.types import Depsgraph

from ..shared.dfs import DfsObject, dfs_collection_objects, dfs_view_layer_objects


class PskInputObjects:
    def __init__(self):
        self.mesh_dfs_objects: list[DfsObject] = []
        self.armature_objects: list[Object] = []


def get_materials_for_mesh_objects(depsgraph: Depsgraph, mesh_objects: Iterable[Object]):
    """
    Yields unique materials used by the given mesh objects.
    If any mesh has no material slots or any empty material slots, None is yielded at the end.
    """
    yielded_materials: set[Material] = set()
    has_none_material = False
    for mesh_object in mesh_objects:
        evaluated_mesh_object = mesh_object.evaluated_get(depsgraph)
        # Check if mesh has no material slots or any empty material slots
        if len(evaluated_mesh_object.material_slots) == 0:
            has_none_material = True
        else:
            for material_slot in evaluated_mesh_object.material_slots:
                material = material_slot.material
                if material is None:
                    has_none_material = True
                else:
                    if material not in yielded_materials:
                        yielded_materials.add(material)
                        yield material
    # Yield None at the end if any mesh had no material slots or empty material slots
    if has_none_material:
        yield None


def get_mesh_objects_for_collection(collection: Collection) -> Iterable[DfsObject]:
    return filter(lambda x: x.obj.type == 'MESH', dfs_collection_objects(collection))


def get_mesh_objects_for_context(context: Context) -> Iterable[DfsObject]:
    if context.view_layer is None:
        return
    for dfs_object in dfs_view_layer_objects(context.view_layer):
        if dfs_object.obj.type == 'MESH' and dfs_object.is_selected:
            yield dfs_object


def get_armature_for_mesh_object(mesh_object: Object) -> Object | None:
    if mesh_object.type != 'MESH':
        return None
    # Get the first armature modifier with a non-empty armature object.
    for modifier in filter(lambda x: x.type == 'ARMATURE', mesh_object.modifiers):
        armature_modifier = typing_cast(ArmatureModifier, modifier)
        if armature_modifier.object is not None:
            return armature_modifier.object
    return None


def _get_psk_input_objects(mesh_dfs_objects: Iterable[DfsObject]) -> PskInputObjects:
    mesh_dfs_objects = list(mesh_dfs_objects)
    if len(mesh_dfs_objects) == 0:
        raise RuntimeError('No mesh objects were found to export.')
    input_objects = PskInputObjects()
    input_objects.mesh_dfs_objects = mesh_dfs_objects
    # Get the armature objects used on all the meshes being exported.
    armature_objects = get_armatures_for_mesh_objects(map(lambda x: x.obj, mesh_dfs_objects))
    # Sort them in hierarchy order.
    input_objects.armature_objects = list(ObjectTree(armature_objects).objects_iterator())
    return input_objects


def get_psk_input_objects_for_context(context: Context) -> PskInputObjects:
    mesh_objects = list(get_mesh_objects_for_context(context))
    return _get_psk_input_objects(mesh_objects)


def get_psk_input_objects_for_collection(collection: Collection) -> PskInputObjects:
    mesh_objects = get_mesh_objects_for_collection(collection)
    return _get_psk_input_objects(mesh_objects)
