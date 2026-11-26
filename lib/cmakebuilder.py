import questionary
import json, os, re, shutil

from os.path import join

script_directory = join(os.path.dirname(os.path.abspath(__file__)), "..")  # Directory where the script is located

with open(join(script_directory, "lib_templates.json")) as f:
    library_templates = json.load(f)
library_template_path = join(script_directory, "lib_templates")

CONFIG_NAME = "cbuild.json"


# --------------------------------------------------------------------------
# cbuild.json
# --------------------------------------------------------------------------

def load_config(path=None):
    path = path or os.getcwd()
    config_path = join(path, CONFIG_NAME)
    if os.path.exists(config_path):
        with open(config_path) as f:
            return json.load(f)
    return {}


def save_config(config, path=None):
    path = path or os.getcwd()
    with open(join(path, CONFIG_NAME), "w") as f:
        json.dump(config, f, indent=4)


# --------------------------------------------------------------------------
# Library templates (lib_templates/<name>/{src,include,make.txt,main_templates})
# --------------------------------------------------------------------------

def setup_library(name, path=None):
    """Copies a template's src/include into <path>/external. Returns (make_string, link_name) or None."""
    path = path or os.getcwd()

    if name not in library_templates:
        print(f"Library setup not found: {name}")
        return None

    lib_path = join(library_template_path, name)
    if not os.path.exists(lib_path):
        print(f"Library setup not found: {name}")
        return None

    template = library_templates[name]

    make_string = ""
    link_name = template.get("link", "")

    make_config_path = join(lib_path, "make.txt")
    if os.path.exists(make_config_path):
        with open(make_config_path) as f:
            make_string = f.read()

    src_path = join(lib_path, "src")
    if os.path.exists(src_path):
        shutil.copytree(src_path, join(path, "external", "src"), dirs_exist_ok=True)

    include_path = join(lib_path, "include")
    if os.path.exists(include_path):
        shutil.copytree(include_path, join(path, "external", "include"), dirs_exist_ok=True)

    main_templates = join(lib_path, "main_templates")
    if os.path.exists(main_templates):
        selection = ["None"]

        for entry in os.listdir(main_templates):
            full_path = os.path.join(main_templates, entry)
            if os.path.isfile(full_path):
                selection.append(entry)

        selected = questionary.select(
            "This library provides templates for main.cpp (Choose None to not apply any template): ",
            choices=selection,
            default="None"
        ).ask()

        if selected and selected != "None":
            os.makedirs(join(path, "src"), exist_ok=True)
            shutil.copy2(join(main_templates, selected), join(path, "src", "main.cpp"))

    print(f"Setup library: {name}")
    return (make_string, link_name)


# --------------------------------------------------------------------------
# CMakeLists.txt generation
# --------------------------------------------------------------------------

def _ensure_project_info(path, config):
    """Projects made before cbuild.json tracked this get it read back from CMakeLists.txt."""
    if all(k in config for k in ("project_name", "version_major", "version_minor")):
        return

    text = ""
    cmake_path = join(path, "CMakeLists.txt")
    if os.path.exists(cmake_path):
        with open(cmake_path) as f:
            text = f.read()

    name = re.search(r"project\(\s*([^\s)]+)", text)
    version = re.search(r"VERSION\s+(\d+)\.(\d+)", text)

    config.setdefault("project_name", name.group(1) if name else os.path.basename(os.path.abspath(path)))
    config.setdefault("version_major", version.group(1) if version else "1")
    config.setdefault("version_minor", version.group(2) if version else "0")


def regenerate(path=None, config=None):
    """Rebuilds CMakeLists.txt from cmake_template.txt + the libraries listed in cbuild.json."""
    path = path or os.getcwd()
    config = config if config is not None else load_config(path)
    _ensure_project_info(path, config)

    executable_name = config.get("executable", "main")
    replacements = {
        "project_name": config["project_name"],
        "version_major": config["version_major"],
        "version_minor": config["version_minor"],
        "executable_name": executable_name,
    }

    libraries = ""
    links = []

    for name in config.get("libraries", []):
        lib_path = join(library_template_path, name)
        if name not in library_templates or not os.path.exists(lib_path):
            print(f"Warning: no template for '{name}', skipping it in CMakeLists.txt")
            continue

        make_string = ""
        make_config_path = join(lib_path, "make.txt")
        if os.path.exists(make_config_path):
            with open(make_config_path) as f:
                make_string = f.read()

        libraries += f"# {'=' * 30} {name} {'=' * 30}\n" + make_string + f"\n# {'=' * 60}\n"

        link_name = library_templates[name].get("link", "")
        if link_name:
            links.append(link_name)

    for key, value in replacements.items():
        libraries = libraries.replace(key, value)

    with open(join(script_directory, "cmake_template.txt")) as f:
        cmake_template = f.read()

    cmake_filled = cmake_template.format(
        libraries=libraries,
        library_links=(
            f"target_link_libraries({executable_name} PRIVATE {' '.join(links)})" if links else ""
        ),
        **replacements,
    )

    output_path = join(path, "CMakeLists.txt")
    if os.path.exists(output_path):
        with open(output_path) as f:
            if f.read() == cmake_filled:
                return
        shutil.copy2(output_path, output_path + ".bak")  # in case it was edited by hand

    with open(output_path, "w") as f:
        f.write(cmake_filled)

    save_config(config, path)


def add_libraries(names, path=None):
    path = path or os.getcwd()
    config = load_config(path)
    libraries = config.setdefault("libraries", [])
    changed = False

    for name in names:
        if name in libraries:
            print(f"{name} is already added.")
            continue
        if setup_library(name, path) is None:
            continue
        libraries.append(name)
        changed = True

    if changed:
        regenerate(path, config)
        print("Regenerated CMakeLists.txt")


def remove_libraries(names, path=None):
    path = path or os.getcwd()
    config = load_config(path)
    libraries = config.setdefault("libraries", [])
    changed = False

    for name in names:
        if name not in libraries:
            print(f"{name} is not in this project.")
            continue
        libraries.remove(name)
        changed = True
        print(f"Removed {name} (files already copied into external/ are left in place)")

    if changed:
        regenerate(path, config)
        print("Regenerated CMakeLists.txt")


def generate(path=None):
    path = path or os.getcwd()

    project_name = questionary.text("Enter your Project Name:").ask()
    executable_name = questionary.text("Enter your Executable Name (default 'main'): ", default="main").ask()
    version_major = questionary.text("Enter Major Version (default 1):", default="1").ask()
    version_minor = questionary.text("Enter Minor Version (default 0):", default="0").ask()

    selected = questionary.checkbox(
        "Select libraries to include: ",
        choices=list(library_templates.keys())
    ).ask() or []

    os.makedirs(join(path, "src"), exist_ok=True)
    os.makedirs(join(path, "include"), exist_ok=True)
    os.makedirs(join(path, "external/src"), exist_ok=True)
    os.makedirs(join(path, "external/include"), exist_ok=True)

    shutil.copytree(join(script_directory, "template", "src"), join(path, "src"), dirs_exist_ok=True)

    libraries = []
    for name in selected:
        if setup_library(name, path) is not None:
            libraries.append(name)

    config = {
        "executable": executable_name,
        "project_name": project_name,
        "version_major": version_major,
        "version_minor": version_minor,
        "libraries": libraries,
    }
    save_config(config, path)
    regenerate(path, config)