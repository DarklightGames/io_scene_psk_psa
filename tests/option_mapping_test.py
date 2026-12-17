"""
Pins the mapping from operator properties to the options objects that the importers and exporters consume.

Each mapping is fed a property group that returns a unique sentinel for every property, so a property that is dropped,
mixed up with another, or read from the wrong place shows up as a mismatch.
"""

from types import SimpleNamespace

import bpy
import pytest

from io_scene_psk_psa.psa.export.operators import create_psa_export_options
from io_scene_psk_psa.psa.import_.operators import psa_import_options_from_property_group
from io_scene_psk_psa.psa.importer import PsaImportOptions
from io_scene_psk_psa.psk.export.operators import get_psk_build_options_from_property_group
from io_scene_psk_psa.psk.import_.operators import get_psk_import_options_from_properties
from io_scene_psk_psa.psk.properties import PskImportMixin


@pytest.fixture(autouse=True)
def reset_scene():
    bpy.ops.wm.read_homefile(app_template='')
    yield


class Sentinel:
    def __init__(self, name: str):
        self.name = name

    def __repr__(self):
        return f'<{self.name}>'


class RecordingPropertyGroup:
    """Returns a unique sentinel for each attribute that is read (unless overridden), and records what was read."""

    def __init__(self, **overrides):
        self._values = dict(overrides)
        self._read: set[str] = set()

    def __getattr__(self, name: str):
        if name.startswith('_'):
            raise AttributeError(name)
        self._read.add(name)
        return self._values.setdefault(name, Sentinel(name))


def get_property_names(cls) -> set[str]:
    names = set()
    for klass in cls.__mro__:
        names.update(getattr(klass, '__annotations__', {}).keys())
    return names


def test_psk_import_options():
    pg = RecordingPropertyGroup()
    options = get_psk_import_options_from_properties(pg)

    # These options have no property; they keep their defaults.
    unmapped_options = {'should_reuse_materials', 'should_import_smoothing_groups'}
    for name, value in vars(options).items():
        if name in unmapped_options:
            continue
        assert value is pg._values.get(name), f'`PskImportOptions.{name}` is not set from the property of that name.'

    # `components` is only read through the `should_import_mesh` and `should_import_armature` getters.
    unread_properties = get_property_names(PskImportMixin) - pg._read - {'components'}
    assert unread_properties == set(), f'Properties that are never passed to the importer: {unread_properties}'


def test_psk_import_options_empty_bdk_repository_id_keeps_default():
    options = get_psk_import_options_from_properties(RecordingPropertyGroup(bdk_repository_id=''))
    assert options.bdk_repository_id is None


PSA_IMPORT_UI_ONLY_PROPERTIES = {
    # Only used to filter the list in the UI.
    'sequence_filter_name',
    'sequence_filter_is_selected',
    'sequence_use_filter_invert',
    'sequence_use_filter_regex',
    # Folded into `action_name_prefix`.
    'should_use_action_name_prefix',
    # Folded into `bone_mapping`.
    'bone_mapping_is_case_sensitive',
    # Not used by the importer at all.
    'compression_ratio_source',
    'compression_ratio_custom',
}


def assert_psa_import_options_match(options: PsaImportOptions, pg: RecordingPropertyGroup):
    for name, value in vars(options).items():
        match name:
            case 'sequence_names' | 'psa_config':
                continue  # Not from the property group.
            case 'action_name_prefix':
                assert value is pg._values['action_name_prefix']
            case 'bone_mapping':
                assert value.is_case_sensitive is pg._values['bone_mapping_is_case_sensitive']
            case _:
                assert value is pg._values.get(name), f'`PsaImportOptions.{name}` is not set from its property.'


@pytest.mark.xfail(strict=True, reason='`should_use_config_file` is not mapped onto the import options.')
def test_psa_import_options():
    from io_scene_psk_psa.psa.import_.properties import PsaImportMixin

    pg = RecordingPropertyGroup(should_use_action_name_prefix=True)
    options = psa_import_options_from_property_group(pg, ['A', 'B'])

    assert options.sequence_names == ['A', 'B']
    assert_psa_import_options_match(options, pg)
    unread_properties = get_property_names(PsaImportMixin) - pg._read - PSA_IMPORT_UI_ONLY_PROPERTIES
    assert unread_properties == set(), f'Properties that are never passed to the importer: {unread_properties}'


@pytest.mark.parametrize(('should_use_action_name_prefix', 'expected'), [(True, 'Prefix_'), (False, '')])
def test_psa_import_options_action_name_prefix(should_use_action_name_prefix, expected):
    pg = RecordingPropertyGroup(
        action_name_prefix='Prefix_', should_use_action_name_prefix=should_use_action_name_prefix
    )
    assert psa_import_options_from_property_group(pg, []).action_name_prefix == expected


def set_scene_transform(scale=2.0, forward_axis='Y', up_axis='X'):
    psx_export = bpy.context.scene.psx_export
    psx_export.scale = scale
    psx_export.forward_axis = forward_axis
    psx_export.up_axis = up_axis


@pytest.mark.parametrize('transform_source', ['SCENE', 'CUSTOM'])
def test_psk_build_options(transform_source):
    set_scene_transform()
    pg = RecordingPropertyGroup(
        transform_source=transform_source,
        bone_collection_list=[
            SimpleNamespace(armature_object_name='A', armature_data_name='AD', index=0, is_selected=True),
            SimpleNamespace(armature_object_name='A', armature_data_name='AD', index=1, is_selected=False),
        ],
        material_name_list=[SimpleNamespace(material_name='M', export_name='Renamed')],
    )
    options = get_psk_build_options_from_property_group(bpy.context.scene, pg)

    transform_source_values = (
        {'scale': 2.0, 'forward_axis': 'Y', 'up_axis': 'X'} if transform_source == 'SCENE' else pg._values
    )
    for name, value in vars(options).items():
        match name:
            case 'scale' | 'forward_axis' | 'up_axis':
                assert value == transform_source_values[name], f'`{name}` is not read from the transform source.'
            case 'bone_collection_indices':
                assert [(x.armature_object_name, x.armature_data_name, x.index) for x in value] == [('A', 'AD', 0)]
            case 'material_name_list':
                assert value == [('M', 'Renamed')]
            case _:
                assert value is pg._values.get(name), f'`PskBuildOptions.{name}` is not set from its property.'


def make_psa_export_property_group(transform_source: str):
    return RecordingPropertyGroup(
        transform_source=transform_source,
        sequence_source='ACTIONS',
        action_list=[],
        bone_collection_list=[
            SimpleNamespace(armature_object_name='A', armature_data_name='AD', index=3, is_selected=True),
        ],
    )


@pytest.mark.parametrize(
    'transform_source',
    [
        pytest.param(
            'SCENE',
            marks=pytest.mark.xfail(
                strict=True, reason='The axes are read from the property group instead of the transform source.'
            ),
        ),
        'CUSTOM',
    ],
)
def test_psa_build_options(transform_source):
    set_scene_transform()
    pg = make_psa_export_property_group(transform_source)
    armature_object = SimpleNamespace(animation_data=None)
    options = create_psa_export_options(bpy.context, [armature_object], pg)

    assert options.armature_objects == [armature_object]
    assert options.sequences == []
    assert [(x.armature_object_name, x.armature_data_name, x.index) for x in options.bone_collection_indices] == [
        ('A', 'AD', 3)
    ]
    for name in (
        'bone_filter_mode',
        'sequence_name_prefix',
        'sequence_name_suffix',
        'sampling_mode',
        'export_space',
        'sequence_source',
        'should_trim_name_whitespace',
    ):
        assert getattr(options, name) is pg._values[name], f'`PsaBuildOptions.{name}` is not set from its property.'

    transform_source_values = (
        {'scale': 2.0, 'forward_axis': 'Y', 'up_axis': 'X'} if transform_source == 'SCENE' else pg._values
    )
    for name in ('scale', 'forward_axis', 'up_axis'):
        assert getattr(options, name) == transform_source_values[name], (
            f'`{name}` is not read from the transform source.'
        )


def test_psa_build_options_requires_an_armature():
    with pytest.raises(RuntimeError, match='No armatures'):
        create_psa_export_options(bpy.context, [], make_psa_export_property_group('CUSTOM'))
