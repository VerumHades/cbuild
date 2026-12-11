# cbuild

`cbuild` bootstraps a small CMake C/C++ project and lets you choose **how** each
library is integrated. The only stable interface is the `cbuild` executable in
`PATH`; everything behind it has been reorganised.

## Strategies

Every registered library offers one or more strategies:

| Strategy | What it does | Typical use |
| --- | --- | --- |
| `direct` | Copies cached headers/sources into `external/` and compiles them from the generated CMakeLists.txt | stb, glad, tinyxml2 |
| `fetch` | Adds a `FetchContent_Declare` / `FetchContent_MakeAvailable` block to CMakeLists.txt | GLFW, fmt, raylib, ... |
| `local` | Runs (optionally) an OS package-manager command, then finds the installed package with `find_package()` | OpenGL, system GLFW, ... |

When you add a library, `cbuild` asks which strategy to use (unless the library
only supports one, or you pass `--strategy`). Local installs show the exact
package command before asking whether to run it; declining just prints the
command for manual installation.

## Commands

```sh
cbuild init                       # interactive: project details + libraries
cbuild init --project-name demo --executable demo --library glfw --library fmt
cbuild add                        # interactive library picker + strategy questions
cbuild add stb_image --strategy direct
cbuild add glfw --strategy local --no-install
cbuild switch glfw --strategy fetch --tag 3.4
cbuild remove stb_image
cbuild list                       # show strategies and what this project uses
cbuild list -i
cbuild info freetype
cbuild build -b Debug -j 4
cbuild run demo -- --app-arg 1
cbuild add-to-path
```

Bare `cbuild` still builds and runs the executable remembered in `cbuild.json`.

## Layout

```text
cbuild              # entrypoint kept in PATH (bash wrapper)
cbuild.py           # CLI
cmake_template.txt  # CMake template; placeholders use {{name}}
libraries.json      # declarative registry (descriptions, versions, packages)
libraries/<name>/   # cached files (`include/`, `src/`, `main_templates/`)
lib/                # registry, config, prompts, CMake generation, operations
```

A library entry looks like this:

```json
"example": {
  "description": "...",
  "homepage": "...",
  "default_strategy": "fetch",
  "requires": ["other-lib"],
  "main_templates": false,
  "strategies": {
    "direct": { "description": "...", "copy": ["include", "src"],
                "after": ["add_library(...)"], "links": ["example"] },
    "fetch":  { "repository": "...", "tag": "1.2.3",
                "options": { "EXAMPLE_TESTS": "OFF" }, "links": ["example"] },
    "local":  { "packages": { "linux": ["apt:libexample-dev"],
                              "darwin": ["brew:example"],
                              "windows": ["vcpkg:example"] },
                "find": ["find_package(example REQUIRED)"], "links": ["example"] }
  }
}
```

Supported snippet fields per strategy: `description`, `links`, `copy`, `after`
(extra CMake lines), `post_target` (CMake lines after `add_executable`), `cmake`
(full custom CMake block), `find`, `packages`, `note`, `repository`, `url`,
`tag`, `options`, `components`, `component_prefix`. `{{project_name}}`,
`{{executable_name}}`, `{{name}}`, `{{tag}}`, `{{components}}` and
`{{components_list}}` are expanded; ordinary CMake `${...}` variables are left
alone.

## Project configuration

`cbuild.json` is versioned (`schema: 2`). Libraries are objects so the chosen
strategy, fetch tag, package and copied-file checksums survive regeneration:

```json
{
  "schema": 2,
  "project_name": "demo",
  "executable": "demo",
  "version_major": "1",
  "version_minor": "0",
  "libraries": {
    "glfw": { "strategy": "local", "package": "apt:libglfw3-dev" },
    "stb_image": {
      "strategy": "direct",
      "files": { "external/include/stb_image.h": "<sha256>" }
    }
  }
}
```

Old v1 configs (a plain list of names) are migrated automatically; the
strategy is inferred from cached files and the old defaults.

Strategies that declare `"components": true` (currently Boost) read
`options.components` from that library's entry. For example:

```json
"boost": {
  "strategy": "local",
  "options": { "components": ["filesystem", "system"] }
}
```

That expands to `find_package(Boost COMPONENTS filesystem system REQUIRED)`
and links `Boost::headers`, `Boost::filesystem` and `Boost::system`. With the
`fetch` strategy the same list sets `BOOST_INCLUDE_LIBRARIES` before
`FetchContent_MakeAvailable(Boost)`. Asio is header-only: the generated target
adds `ASIO_STANDALONE`, `Threads::Threads` on Unix and `ws2_32` on Windows.

Directly copied files are tracked by checksum. `cbuild remove` deletes only
files that still match, and leaves locally modified files in place with a
warning.

## Extending the registry

Put a `cbuild.libraries.json` file in the project root with the same `libraries`
structure. Cached files for those libraries go into
`cbuild_libraries/<name>/` (override with `library_dir` in that file).
Project entries cannot shadow built-in names.

## Requirements

Python 3.10+ and CMake 3.14+. `questionary` is optional: when it is installed
(`pip install -r requirements.txt`) you get arrow-key menus; otherwise plain
text prompts are used. `cbuild` prefers `.venv/bin/python`, then
`myenv/bin/python`, then `python3` from `PATH`.
