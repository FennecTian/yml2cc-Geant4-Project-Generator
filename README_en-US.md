# yml2cc

![License](https://img.shields.io/badge/License-MIT-blue) ![Python](https://img.shields.io/badge/Language-Python-blue) ![Geant4](https://img.shields.io/badge/Framework-Geant4-orange) ![YAML](https://img.shields.io/badge/Configuration-YAML-red)

[简体中文](./README.md) | **English Version**

`yml2cc` is a YAML-based Geant4 geometry project generator. By isolating the essential user-provided information required for Geant4 modeling and automatically generating the boilerplate code common to standard Geant4 projects, it significantly lowers the engineering effort needed to build a Geant4 simulation project. It reads a detector geometry description from a YAML file and generates a ready-to-compile-and-run Geant4 CMake project, with support for built-in Geant4 solids, STL models, and basic Boolean solids.

This repository also includes a PyVista/Qt viewer for quickly inspecting the YAML geometry hierarchy, STL placements, colors, and approximate shapes before generating and compiling the Geant4 project.

Due to some updates of yml2cc, the viewer is temporarily removed from the repository and may be updated and improved later.

## File Overview

```text
.
├── yml2cc.py                    # YAML-to-Geant4 C++ project generator
├── construct.yml                # Example geometry description file
├── requirements.txt             # Generator runtime dependency (PyYAML)
├── example/                     # Example Geant4 project and build script
│   ├── CMakeLists.txt           # CMake configuration for the example project
│   ├── main.cc                  # Program entry point for the example project
│   ├── build_and_run.sh         # Script to generate, build and run the example project
│   ├── include/                 # Example project headers
│   ├── src/                     # Example project sources
│   ├── init_vis.mac             # Visualization initialization macro
│   ├── vis.mac                  # Visualization command macro
│   ├── gui.mac                  # GUI macro
│   ├── *.STL                    # STL models used by the example project
│   ├── licenses/                # Third-party licenses for the example project
│   └── THIRD_PARTY_NOTICES.md   # Third-party notices for the example project
├── models/                      # Example STL models
├── licenses/                    # Third-party licenses (CADMesh, Geant4)
├── tests/test_yml2cc/           # pytest regression tests
│   ├── README.md                # Test documentation
│   ├── conftest.py              # Test fixtures
│   └── test_*.py                # Test cases by feature
├── THIRD_PARTY_NOTICES.md       # Third-party notices
├── README.md                    # Chinese documentation
├── README_en-US.md              # English documentation
└── LICENSE                      # MIT license
```

## Dependencies

The generator itself requires:

- Python 3
- PyYAML
- (Optional) Geant4 development environment, for compiling the generated C++ project
- (Optional) CMake 3.16 or higher
- (Optional) A C++17-compatible compiler

Generating a Geant4 project only uses Python and does not depend on C++ or Geant4. However, they are required later to build and run the actual simulation—the generator only assists with geometry modeling and does not provide simulation capabilities itself.

The viewer additionally requires:

> ⚠️ **Notice:**
> This feature is temporarily unavailable with the new version of yml2cc and has currently been removed from the repository.

```bash
pip install -r g4_yml_pyvista_viewer_requirements.txt
```

Or equivalently:

```bash
pip install pyvista pyvistaqt PyQt6 PyYAML numpy
```

## Quick Start

Generate a Geant4 project using `construct.yml` in the current directory:

```bash
python yml2cc.py -f construct.yml
```

If `-f/--file` is omitted, the script processes all `.yml` files in the current directory:

```bash
python yml2cc.py
```

In the example configuration, `projectname` is `test`, which generates:

```text
test/
├── CMakeLists.txt
├── main.cc
├── build_and_run.sh
├── init_vis.mac
├── vis.mac
├── gui.mac
├── include/
└── src/
```

The generated project includes only a simple 2.45 MeV neutron source and the default `FTFP_BERT` physics list so you can verify the geometry in an actual simulation and fire a few particles to inspect their trajectories. No sensitive detectors or simulation outputs are defined.

Enter the generated directory, build, and run:

```bash
cd test
./build_and_run.sh
```

`build_and_run.sh` automatically switches to the directory where the script resides, so it can also be invoked directly from other directories. It supports the following options:

- `-r, --reconstruction`: Runs `python yml2cc.py -f <construct.yml> -c` first to update the geometry, then recompiles and runs.
- `--clear`: Removes the existing `build` directory before compiling to perform a clean rebuild.
- `-h, --help`: Displays help information.

You can also build manually:

```bash
cd test
mkdir -p build
cd build
cmake ..
make
./test
```

In batch mode, you can pass a Geant4 macro file:

```bash
./test run.mac
```

## Updating Geometry Construction Only

If you have already generated a full project and only want to update `Construct()` in `src/DetectorConstruction.cc` based on the YAML file, use:

```bash
python yml2cc.py -f construct.yml --construction-only
```

This mode preserves other files in the generated project, making it ideal when you have manually modified source files, macros, or CMake configurations and only want to refresh the geometry portion. Specifically, it updates the header includes and the `Construct()` function in `DetectorConstruction.cc`. Because modifying the detector structure may add or remove STL models, `CMakeLists.txt` is also refreshed.

Note: `--construction-only` requires the target project directory and `src/DetectorConstruction.cc` to already exist.

## Editing the YAML File

A minimal YAML file must contain:

```yaml
namespace: testname
projectname: test
world:
  material: G4_AIR
  shape: G4Box
  parameters: 50.0*m, 50.0*m, 50.0*m
```

Field descriptions:

- `namespace`: C++ namespace for the generated classes; defaults to `G4` if left empty.
- `projectname`: Name of the generated project directory, CMake project, and executable; defaults to `TestProject` if left empty.
- `world`: Outermost world volume; required and must be unique.

Each volume uses the following structure:

```yaml
volume_name:
  material: G4_WATER
  shape: G4Box
  parameters: 10*cm, 10*cm, 10*cm
  position: [0, 0, 0]
  rotation:
    - z: 45*deg
  color: [0.0, 1.0, 1.0, 0.5]
  subvolumes:
    child_volume:
      material: G4_AIR
      shape: G4Tubs
      parameters: 0, 5*cm, 10*cm, 0, 360*deg
```

Required fields:

- `material`
- `shape`

Optional fields:

- `parameters`: Constructor arguments for a built-in Geant4 solid, written verbatim into C++.
- `position`: Position relative to the mother volume, e.g., `[1.0*m, 0, 0]`.
- `rotation`: List of rotations applied sequentially in the order listed in YAML.
- `color`: RGBA array such as `[r, g, b, a]`, or a Geant4 color name such as `White`.
- `subvolumes`: Dictionary of child volumes; can be nested recursively.
- `placements`: Explicitly lists multiple placements of this volume; see [Physical Volume Replication Rules](#physical-volume-replication-rules) for details.
- `copynumber`: Number of copies or copy-number range for indexed placement; see [Physical Volume Replication Rules](#physical-volume-replication-rules) for details.
- `checkoverlap`: Whether to enable construction-time overlap checking for this physical volume (PV); see [Overlap Check Rules](#overlap-check-rules) for details.

See the example configuration `construct.yml` in the repository for more examples of adding volumes.

## Additional Header Rules

If `Construct()` needs headers that are not automatically collected by the generator (such as `<vector>`, custom classes, or experiment framework headers), you can add them via top-level `includes` in the YAML file:

```yaml
includes:
  - G4Cons
  - G4Box
  - <cmath>
  - <vector>
  - MyCustomHeader.hpp
```

Formatting rules for each entry:

- Plain names without `.` automatically get Geant4's `.hh` extension and double quotes: `G4Cons` → `#include "G4Cons.hh"`.
- Names that already contain an extension are kept as-is and wrapped in double quotes: `MyCustomHeader.hpp` → `#include "MyCustomHeader.hpp"`.
- Entries already wrapped in `<...>` or `"..."` are used verbatim without appending any extension: `<cmath>` → `#include <cmath>`.

Restrictions and behavior:

- A header name itself cannot contain whitespace, `<`, `>`, double quotes, or `#`; otherwise, the generator reports an error and exits to avoid producing invalid `#include` directives.
- Additional headers are appended after automatically collected headers and deduplicated automatically (for example, listing `G4Box` in `includes` when it is already auto-collected will not produce duplicate lines).
- `--construction-only` mode also updates headers: existing `#include` lines (including manually added ones) are preserved as-is, and any missing entries are appended to the end of the top include block.

## Variable Rules

If intermediate variables are needed during modeling (for example, defining the world half-length as a constant or reusing coordinates), you can define them at the top level of the YAML file using `variables`:

```yaml
variables: |
  G4double worldHalfSize = 50.0 * m;
  G4ThreeVector position1 = G4ThreeVector(1.0*m, 1.0*m, 0.0*m);
  auto position2 = new G4ThreeVector(2*cm, 2*cm, 2*cm);
```

You can also write them as a list, with one statement per entry, which is equivalent to the multi-line block style:

```yaml
variables:
  - G4double worldHalfSize = 50.0 * m;
  - auto position2 = new G4ThreeVector(2*cm, 2*cm, 2*cm);
```

These statements are written verbatim into the variables section at the beginning of `Construct()`, before materials, geometry, and visualization code, so subsequent fields can reference them directly:

```yaml
world:
  material: G4_AIR
  shape: G4Box
  parameters: worldHalfSize, worldHalfSize, worldHalfSize
```

Rules and notes:

- Under the hood, this directly injects C++ code, offering considerable flexibility—including complex variable definitions.
- You are responsible for ensuring valid C++ syntax. A multi-line string block is written verbatim as a whole into the variables section without line-by-line processing; a list is written line by line, and a warning is printed if a trailing `;` is missing.
- Variables are written in the order they appear, so later variables can reference earlier ones.
- Common headers such as `G4SystemOfUnits` are automatically included, allowing direct use of units like `m`, `cm`, and `deg`.
- The variables section is enclosed by fixed markers and is always generated even if `variables` is not defined:

```cpp
// This section is automatically managed by yml2cc.
// Do not modify its contents manually.
// Changes will be overwritten during reconstruction.
//
// YML2CC BEGIN VARIABLES: 8f3a2b71-6d94-4ca8-b2e5-17c09a4f6d83

const G4double worldSize = 50.0 * m;

// YML2CC END VARIABLES: 8f3a2b71-6d94-4ca8-b2e5-17c09a4f6d83
```

- This block is regenerated from YAML on every run (including `--construction-only`). Do not manually edit content between the markers, or your changes will be overwritten on the next update.

## Defining Materials

Built-in NIST materials are specified directly as strings:

```yaml
material: G4_STAINLESS-STEEL
```

Custom materials are specified as dictionaries:

```yaml
material:
  name: pXylene
  density: 0.861*g/cm3
  components:
    - element: C
      fraction: 8
    - element: H
      fraction: 10
```

The generator produces the corresponding C++ code using `G4NistManager::FindOrBuildMaterial()` or `G4Material`.

## Supported Shapes

### Built-in Geant4 Solids

The `parameters` of a built-in solid are passed verbatim to its constructor:

```yaml
shape: G4Box
parameters: 50.0*m, 50.0*m, 50.0*m
```

Geant4 solids currently recognized by the generator include:

```text
G4Box, G4Tubs, G4CutTubs, G4Cons, G4Para, G4Trd, G4Sphere,
G4Trap, G4Orb, G4Torus, G4Polycone, G4GenericPolycone,
G4Polyhedra, G4EllipticalTube, G4Ellipsoid, G4EllipticalCone,
G4Hype, G4Tet, G4ExtrudedSolid, G4TwistedBox, G4TwistedTrap,
G4TwistedTrd, G4GenericTrap, G4TwistedTubs
```

### STL

STL models are loaded via the generated built-in `CADMesh.hh`:

```yaml
shape: STL
file: ./models/Scintillator.STL
scale: 1.0
offset: [0.0, 0.0, 0.0]
```

Notes:

- `file` can be an absolute path or a path relative to the directory containing the YAML file.
- When generating the project, STL files are copied into the project directory.
- Before copying, non-ASCII bytes are replaced with ASCII characters to prevent read failures caused by encoding issues in STL headers or file contents.

### Boolean Solids

Supported operations:

- `union`
- `intersection`
- `subtraction`

Example:

```yaml
shape: subtraction
subshape1:
  name: outer
  shape: G4Box
  parameters: 10*cm, 10*cm, 10*cm
subshape2:
  name: inner
  shape: G4Box
  parameters: 5*cm, 5*cm, 12*cm
shape2position: [2*cm, 0, 0]
shape2rotation:
  - x: 45*deg
```

`shape2position` and `shape2rotation` specify the position and rotation of the second subshape relative to the first subshape.

## Physical Volume Replication Rules

In Geant4, the same logical volume (LV) can be placed multiple times, with each placement distinguished by a different copy number. `yml2cc` supports two styles, which can also be mixed within the same volume:

- `placements`: Explicitly list each individual placement.
- Indexed placement: Specify `position` / `rotation` as indexable variables defined in the variables section to batch-index positions and rotations.

### Explicit `placements`

```yaml
referenceBlocks:
  material: G4_Al
  shape: G4Box
  parameters: 15*mm, 20*mm, 25*mm
  placements:
    - position: [-0.4*m, -0.4*m, 0]
      rotation:
        - z: 30*deg
      copynumber: 9
    - copynumber: 7
```

- When `placements` is present, the volume's own top-level `position` and `rotation` are ignored for placement.
- `placements` must be a non-empty list, where each entry must be a dictionary containing `copynumber`.
- For explicit placements, `copynumber` must be an integer (`G4int`) between 0 and 2³¹−1.
- `position` and `rotation` in each entry are optional and default to the origin and no rotation, respectively. In the second entry of the example above, both are omitted, leaving only `copynumber`.
- Only one solid volume (SV) and one logical volume (LV) are created, while multiple physical volumes (PVs) are generated in list order, named `referenceBlocksPV0`, `referenceBlocksPV1`, and so on. For a single placement (without `placements`), the copy number defaults to 0.

### Indexed Placement

When at least one of `position` or `rotation` is a string, the placement is treated as an indexed placement: the string should be an indexable variable defined in the variables section (such as `std::array` or `std::vector`), and the generator indexes positions and rotations from it using the same sequence of indices.

```yaml
includes:
  - <array>

variables: |
  const std::array<G4ThreeVector, 3> calibrationPositions = {
      G4ThreeVector(-1.2*m, -0.9*m, 0),
      G4ThreeVector(-1.2*m, -0.7*m, 0),
      G4ThreeVector(-1.2*m, -0.5*m, 0)
  };

world:
  # ...
  subvolumes:
    calibrationCell:
      material: G4_WATER
      shape: G4Box
      parameters: 20*mm, 20*mm, 30*mm
      position: calibrationPositions
      rotation:
        - x: 15*deg
      copynumber: 3
```

- Indexed placement requires `copynumber`; conversely, an ordinary single placement cannot have a top-level `copynumber`.
- Whichever property is fixed (`rotation` in the example above) is constructed once and reused inside the loop.
- The string must be non-empty single-line text. The generator does not validate C++ syntax; it only checks whether the text appears in the variables section and prints a warning if not found.
- The generated PV variable is uniformly named `<volume_name>PV`, with copies distinguished by their copy numbers.

`copynumber` supports the following formats, where all intervals are half-open (`[start, end)`) with non-negative integer endpoints:

| Format                       | Meaning                                                                                                         |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `N`                        | Places `N` copies; both copy numbers and variable indices run from 0 to `N − 1`                            |
| `[c0, c1]`                 | Copy numbers run from `c0` to `c1 − 1`; variable indices start from 0, with count `c1 − c0`             |
| `[c0, step, c1]`           | Copy numbers increment or decrement from `c0` by `step` (excluding `c1`); variable indices start from 0   |
| `[c0, c1, i0, i1]`         | Copy numbers run from `c0` to `c1 − 1` and variable indices run from `i0` to `i1 − 1` (equal lengths) |
| `[c0, cs, c1, i0, is, i1]` | Copy numbers and variable indices each step by their own stride (`cs`, `is`); both counts must be equal     |

- `step` must be a non-zero integer whose sign matches the interval direction: positive when `c0 < c1`, negative when `c0 > c1`.
- The generator verifies that both ranges have equal counts and that the resulting copy numbers and indices fit within `G4int`, reporting an error otherwise.
- `copynumber: 0` places zero copies and generates an empty loop.

Each entry in `placements` can independently use either explicit or indexed placement, making it possible to mix fixed positions, fixed rotations, range mappings, and individual standalone placements:

```yaml
detectorArea:
  material: G4_AIR
  shape: G4Tubs
  parameters: 0, 35*mm, 60*mm, 0, 360*deg
  placements:
    - position: detectorPositions
      rotation: detectorRotations
      copynumber: [10, 13]                 # copy = 10, 11, 12; index = 0, 1, 2
    - position: oddGroupPositions
      rotation:
        - z: 15*deg
      copynumber: [21, 2, 27]              # copy = 21, 23, 25; index = 0, 1, 2
    - position: detectorPositions
      copynumber: [30, 33, 6, 9]           # copy = 30, 31, 32; index = 6, 7, 8
    - position: detectorPositions
      rotation: detectorRotations
      copynumber: [45, -2, 39, 14, -2, 8]  # copy = 45, 43, 41; index = 14, 12, 10
```

Restrictions:

- Within the same volume, `placements` and a top-level `copynumber` cannot be used simultaneously.
- The `world` volume can only be placed once and cannot use `placements`, `copynumber`, or indexed placement.

At runtime, you can retrieve the copy number using `GetCopyNumber(depth)`. For example, for a `scintillator` volume inside `detectorArea`, when recording responses in the scintillator, `GetCopyNumber(1)` gives the channel number of the outer `detectorArea`, while `GetCopyNumber(0)` gives the copy number of the scintillator itself.

## Overlap Check Rules

The last argument of each `G4PVPlacement` controls whether construction-time overlap checking against already placed volumes is performed for that PV.

- When unspecified, the `DetectorConstruction` member `fCheckOverlaps` is used. It defaults to `true` in the header file, enabling overlap checks for all PVs by default.
- Set `checkoverlap: false` in a volume definition to disable overlap checking for that PV, or `true` to enable it explicitly.
- When using `placements`, set `checkoverlap` individually inside each corresponding placement entry.

```yaml
placements:
  - position: [-1.0*m, 0.6*m, 0]
    copynumber: 100

  - position: [1.0*m, 0.6*m, 0]
    copynumber: 101
    checkoverlap: false  # Disable construction-time overlap check for this PV only
```

- In indexed placements, `checkoverlap` can also be specified as an indexable variable from the variables section, indexed alongside position and rotation; alternatively, it can be a Boolean or the string `"true"` / `"false"` (case-insensitive).

```yaml
variables: |
  const std::vector<G4bool> sectorOverlapChecks = {true, false, true, false};

# ...
sectorArray:
  material: G4_Al
  shape: G4Tubs
  parameters: 45*mm, 75*mm, 15*mm, 0, 40*deg
  position: [0, -1.0*m, 0]
  rotation: sectorRotations
  copynumber: 4
  checkoverlap: sectorOverlapChecks
```

- In non-indexed placements, `checkoverlap` must be a Boolean or the string `"true"` / `"false"`; any other string causes an error.
- Disabling overlap checking only skips the construction-time overlap test without altering the geometry. It is intended for known, deliberate overlaps (such as tightly fitted envelope volumes). It is recommended to run once with default checks enabled to rule out unintended overlaps before disabling checks selectively.

## Executing Code Before Return

If you need to execute custom code right before `Construct()` returns the world volume, use `beforereturn` at the top level of the YAML file:

```yaml
beforereturn: |
  G4cout << "Note: Construct Finished." << G4endl;
```

The content is inserted verbatim near the end of `Construct()`, immediately before `return worldPV;` and after the variables, materials, geometry, and visualization code:

```cpp
// This section is automatically managed by yml2cc.
// Do not modify its contents manually.
// Changes will be overwritten during reconstruction.
//
// YML2CC BEGIN BEFORE RETURN: b85992af-5e7f-45ea-ae52-115e088cd755

G4cout << "Note: Construct Finished." << G4endl;

// YML2CC END BEFORE RETURN: b85992af-5e7f-45ea-ae52-115e088cd755

    return worldPV;  // always return the world physical volume
```

Rules and notes:

- The content is written verbatim without C++ syntax checking; you must ensure all statements are complete and valid.
- Only strings are accepted; if another type (such as a number or list) is provided, the key is ignored and produces no output.
- Suitable for printing status messages or performing extra initialization or cleanup after geometry construction; do not return early or replace `worldPV` here.
- Like the variables section, this block is managed by fixed markers and regenerated from YAML on every run (including `--construction-only`). Do not manually add content between the markers.

## Geometry Viewer

> ⚠️ **Notice:**
> This feature is temporarily unavailable with the new version of yml2cc and has currently been removed from the repository.

Launch the viewer and open the example YAML file:

```bash
python g4_yml_pyvista_viewer.py -f construct.yml
```

You can also start it without arguments and choose a YAML file from the menu:

```bash
python g4_yml_pyvista_viewer.py
```

Viewer features:

- Parses `yml2cc.py`-style YAML geometry descriptions.
- Displays the volume tree, shape, material, and bounds.
- Supports showing/hiding volumes, selection highlighting, and resetting the camera.
- Watches the YAML file and referenced STL files for changes and automatically refreshes on save.
- Supports common shapes used in the examples, including `G4Box`, `G4Tubs`, `G4Cons`, STL models, and Boolean operations.
- Uses approximate previews or placeholder meshes for certain complex solids.

Note: PyVista Boolean operations are intended solely for quick previewing and are not equivalent to Geant4 geometry navigation or overlap checking. Always compile and run the generated Geant4 project and check its overlap output for final validation.

## STL Assembly Helper Tool

> ⚠️ **Notice:**
> This feature is temporarily unavailable with the new version of yml2cc and has currently been removed from the repository.

`viewer2.py` is a standalone STL assembly manager for loading STL files from a folder, setting material strings, and exporting YAML. Run it with:

```bash
python viewer2.py
```

It is useful for quickly bootstrapping an initial YAML file from a set of STL models, after which you can manually fill in the `world` volume, positions, rotations, materials, and parameters according to your Geant4 geometry needs.

## Troubleshooting

### Geant4 Not Found

Make sure the Geant4 environment is loaded in your current shell. For example, when using a system or Conda installation, activate the corresponding environment before running `cmake ..`.

### STL File Not Found

If the YAML file contains:

```yaml
file: ./models/PMTHolder.STL
```

the path is resolved relative to the directory containing the YAML file. Make sure `models/PMTHolder.STL` actually exists at that relative path.

### Target Project Directory Already Exists

The generator reuses the directory specified by `projectname` and overwrites automatically generated files inside it. If you have manually modified the generated project, use `--construction-only` to update only the geometry construction code, or back up your manual changes beforehand.

### C++ Compilation Errors in Parameter Expressions

`parameters` is written directly into C++ code, so it must match the constructor signature of the corresponding Geant4 solid and use valid Geant4 units and expressions.

### Discrepancies Between Viewer Preview and Geant4 Simulation

The viewer is meant for quickly verifying whether positions, hierarchy, colors, and models look roughly right. For complex solids, Boolean operations, and exact navigation precision, always rely on the compiled Geant4 project.

## License

The original code of yml2cc is licensed under the MIT License. See [LICENSE](LICENSE) for details.

This project incorporates third-party source code and templates from Geant4 and CADMesh. These components remain subject to their respective licenses.

- **Geant4** — Geant4 Software License 1.0. See [licenses/Geant4.txt](licenses/Geant4.txt).
- **CADMesh** — MIT License. See [licenses/CADMesh.txt](licenses/CADMesh.txt).

This product includes software developed by Members of the Geant4 Collaboration (http://cern.ch/geant4).

For further information regarding third-party components, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

yml2cc is an independent project and is not officially affiliated with or endorsed by the Geant4 Collaboration.
