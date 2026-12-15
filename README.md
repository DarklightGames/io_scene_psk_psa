[![Blender](https://img.shields.io/badge/Blender%20Extension-Download-blue?logo=blender&logoColor=white)](https://extensions.blender.org/add-ons/io-scene-psk-psa/ "Download Blender")
[![tests](https://github.com/DarklightGames/io_scene_psk_psa/actions/workflows/main.yml/badge.svg)](https://github.com/DarklightGames/io_scene_psk_psa/actions/workflows/main.yml)

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/L4L3853VR)

This Blender addon allows you to import and export meshes and animations to and from the [PSK and PSA file formats](https://wiki.beyondunreal.com/PSK_%26_PSA_file_formats) used in many versions of the Unreal Engine.

This software is licensed under the [GPLv3](https://www.gnu.org/licenses/gpl-3.0.html) license.

# Installation
For Blender 4.2 and higher, download the latest version from the [Blender Extensions](https://extensions.blender.org/add-ons/io-scene-psk-psa/) platform.

For Blender 4.1 and lower, see [Legacy Compatibility](#legacy-compatibility).

# Features
* Bones can be re-oriented to point at their children (like a regular FK rig) without affecting the compatibility of PSK/PSA exports with the original skeleton.
* [Bone collections](https://docs.blender.org/manual/en/latest/animation/armatures/bones/bone_collections.html#bone-collections) can be excluded from PSK/PSA export (useful for excluding non-contributing bones such as IK controllers).
* [Collection Exporters](https://docs.blender.org/manual/en/latest/scene_layout/collections/collections.html#exporters) for reliable, repeatable export workflow.
* Non-standard model data (.pskx) is supported for import (vertex normals, extra UV channels, vertex colors, shape keys) and, for export, vertex normals only. Note that the vast majority of Unreal Engine versions cannot import PSKX files.
* Manual re-ordering and renaming of materials on export.
* Non-standard animation data is supported for import only (scale keys).
* Fine-grained PSA sequence importing for efficient workflow when working with large PSA files.
* PSA sequence metadata (e.g., frame rate) is preserved on import, allowing this data to be reused on export.
* PSA sequences can be exported directly from actions or delineated using a scene's [timeline markers](https://docs.blender.org/manual/en/latest/animation/markers.html), pose markers, or NLA track strips, allowing direct use of the [NLA](https://docs.blender.org/manual/en/latest/editors/nla/index.html) when creating sequences.
* Compress exported sequences via resampling ratios or frame quotas.

# Usage

## Import

### Importing a PSK/PSKX
1. Navigate to `File` > `Import` > `Unreal PSK (.psk/.pskx)`.
2. Select the PSK file you want to import and click `Import`.

### Importing a PSA
1. Select an armature that you want import animations for.
2. Navigate to `File` > `Import` > `Unreal PSA (.psa)`.
3. Select the PSA file you want to import.
4. Select the sequences that you want to import and click `Import`.

## Export
It is highly recommended to use the provided [Collection Exporters](https://docs.blender.org/manual/en/latest/scene_layout/collections/collections.html#exporters) workflow, since it allows for highly reliable, repeatable exports of both PSK and PSA files. However, the traditional export workflow is available as well.

### Exporting a PSK
1. Select the mesh objects you wish to export.
2. Navigate to `File` > `Export` > `Unreal PSK (.psk/.pskx)`.
3. Enter the file name and click `Export`.

> [!NOTE]
> Enabling `Vertex Normals` under `Extended Format` exports a PSKX file. The vast majority of Unreal Engine versions do not accept importing PSKX files, so leave it disabled unless your target tool supports it.

### Exporting a PSA
1. Select the armature objects you wish to export.
2. Navigate to `File` > `Export` > `Unreal PSA (.psa)`.
3. Enter the file name and click `Export`.

> Note that in order to see the imported actions applied to your armature, you must use the [Dope Sheet](https://docs.blender.org/manual/en/latest/editors/dope_sheet/introduction.html) or [Nonlinear Animation](https://docs.blender.org/manual/en/latest/editors/nla/introduction.html) editors.

# FAQ

## Why can't I see the animations imported from my PSA?
Simply importing an animation into the scene will not automatically apply the action to the armature.

The PSA importer creates [Actions](https://docs.blender.org/manual/en/latest/animation/actions.html) for each of the selected sequences in the PSA. These actions can be applied to your armature via the [Action Editor](https://docs.blender.org/manual/en/latest/editors/dope_sheet/action.html) or [NLA Editor](https://docs.blender.org/manual/en/latest/editors/nla/index.html).

The reason for this behavior is in part because a PSA can have multiple sequences imported from it, and also that it's generally bad form for importers to modify the scene in ways that the user may not expect.

## Why are imported PSKs too big/too small?
The PSK format, unlike other more modern formats, has no explicit or implicit unit system. Each game has its own convention as to what the base distance unit will represent. As such, this addon makes no assumptions as to the unit scale of the imported PSKs. If you think that your models are being imported into Blender either too big or too small, there are a couple ways to remedy this.

The method I prefer is to simply change the Blender [scene properties](https://docs.blender.org/manual/en/5.0/scene_layout/scene/properties.html#units) to match the unit system and scale for the game you're using. This is non-destructive and ensures that the unit scaling of any PSK or PSA exports from Blender will match the source file from which it was derived.

The second option is to simply change the `Scale` value on the PSK import dialog. This will scale the armature by the factor provided. Note that this is more destructive, but may be preferable if you don't intend on exporting PSKs or PSAs to a game engine.

## Why do the imported bones point in different directions than the bones in the game's skeleton?
PSK files don't store where a bone points or how long it is, so by default the importer re-orients the bones to point at their children, like a regular FK rig. Choose `Original` for `Bone Orientation` on the import dialog if you would rather keep the orientation from the PSK file.

Exports are not affected. The original orientation of every bone is remembered (see the `PSK Bone` panel in the `Bone` tab), so PSKs and PSAs you export, and PSAs you import, stay compatible with the original skeleton.

### Troubleshooting
| Problem | Fix |
| --- | --- |
| A bone points at the wrong child, or somewhere odd (weapon, IK or other helper bones, for example). | Select the bones and use `Restore Original Transform` (the `Restore Original` button in the `PSK Bone` panel, or the button in the `PSK Armature` panel in the `Armature` tab). The bones go back to their PSK orientation, and optionally to their imported position (`Restore Position`). |
| The bones at the ends of chains (fingertips, toes) are too short or too long. | Change `Leaf Bone Length` on the import dialog: `Automatic` makes them short, `Match Parent` makes them as long as the bone before them, and `Fixed` uses the `Bone Length` you set. |
| Animations play back wrong on connected bones. | `Connect Bones` is off by default because Blender ignores the translation of connected bones, and many PSA animations translate them. Import without it, or disconnect the bones. The PSA importer warns you when this happens. |
| Animations deform the mesh incorrectly after I moved some bones. | PSA animations are made for the positions the bones had when they were imported. The PSA importer warns you about bones that have moved. Move them back, or use `Restore Original Transform` with `Restore Position`, before importing the animations. |
| Animations I imported earlier look different after restoring the orientation. | The keys were made for the previous orientation of the bones. Restore the bones first, then import the animations again. |
| Scale animations look wrong. | Scale keys that aren't uniform (the same on all axes) may not play back correctly on re-oriented bones. Import with `Original` as the `Bone Orientation` if you need them. |

## How do I control shading for PSK exports?
The standard PSK format does not support vertex normals and instead uses [smoothing groups](https://en.wikipedia.org/wiki/Smoothing_group) to control shading. A mesh's Custom Split Normals Data is ignored unless you enable `Vertex Normals` under `Extended Format` in the export options, which writes a PSKX file instead (note that the vast majority of Unreal Engine versions cannot import PSKX files, so only enable this if your target tool supports it). The exported vertex normals are the average of the normals of the face corners sharing each vertex, so custom split normals, sharp edges and the Edge Split modifier all affect the result. Without that option, the best way to control shading is to use sharp edges and the Edge Split modifier.

## Why are the mesh normals not accurate when importing a PSK extracted from [UE Viewer](https://www.gildor.org/en/projects/umodel)?
If preserving the mesh normals of models is important for your workflow, it is *not recommended* to export PSK files from UE Viewer. This is because UE Viewer makes no attempt to reconstruct the original [smoothing groups](https://en.wikipedia.org/wiki/Smoothing_group). As a result, the normals of imported PSK files will be incorrect when imported into Blender and will need to be manually fixed.

There is a [pull request](https://github.com/gildor2/UEViewer/pull/277) to add support for exporting explicit normals from UE Viewer, although UEViewer's maintainer has seemingly abandoned the project.

# Legacy Compatibility
Below is a table of the latest addon versions that are compatible with older versions of Blender. These versions are no longer maintained and may contain bugs that have been fixed in newer versions. It is recommended to use the latest version of the addon for the best experience.

| Blender Version| Addon Version |
|-|-|
| [4.1](https://www.blender.org/download/releases/4-1/)        | [7.0.0](https://github.com/DarklightGames/io_scene_psk_psa/releases/tag/7.0.0) |
| [4.0](https://www.blender.org/download/releases/4-0/)        | [6.2.1](https://github.com/DarklightGames/io_scene_psk_psa/releases/tag/6.2.1) |
| [3.4 - 3.6](https://www.blender.org/download/lts/3-6/)       | [5.0.6](https://github.com/DarklightGames/io_scene_psk_psa/releases/tag/5.0.6) |
| [2.93 - 3.3](https://www.blender.org/download/releases/3-3/) | [4.3.0](https://github.com/DarklightGames/io_scene_psk_psa/releases/tag/4.3.0) |

# Development
This project uses [uv](https://docs.astral.sh/uv/); no separate Blender installation is needed.

```bash
uv run test               # Test against the newest supported Blender version
uv run test 5.0 5.2       # Test against specific versions
uv run test all           # Test against all supported versions
uv run test -- -k psa     # Pass extra arguments to pytest
uv run ruff format        # Format the code (CI fails if it isn't formatted)
```

To format code automatically on every commit, install the pre-commit hook once:

```bash
uv run pre-commit install
```

To build the extension archive:

```bash
mkdir -p dist
uv run tools/blender_extension.py build --source-dir io_scene_psk_psa --output-dir dist
```

The supported Blender versions are defined by the `blender-*` dependency groups in [`pyproject.toml`](pyproject.toml).

For now, the tests are not exhaustive and primarily focus on sanity checking the most common use cases (PSK & PSA import). New tests will likely be made to cover new features and prevent further regressions of reported issues.
