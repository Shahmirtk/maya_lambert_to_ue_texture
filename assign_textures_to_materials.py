# assign_textures_to_materials.py
# Place in your project and run from the Editor (see instructions below).
# Requires the "Python Editor Script Plugin" enabled.
import sys
import re
import unreal

# --- CONFIG --------------------------------------------------------
# Set this to the content folder containing the materials you want to process.
# Example: "/Game/Materials/MyMaterialsFolder"
# TARGET_FOLDER = "/Game/Game/Anemo/2"     # <<-- edit this to your folder path

def get_target_folder_from_args():
    """
    Reads TARGET_FOLDER from command-line args.
    Usage:
        py script.py /Game/Path/To/Folder
    """
    if len(sys.argv) < 2:
        unreal.log_error(
            "No TARGET_FOLDER provided.\n"
            "Usage: py script.py /Game/Path/To/Folder"
        )
        return None

    folder = sys.argv[1]

    # Basic sanity check for Unreal content paths
    if not folder.startswith("/Game"):
        unreal.log_error(
            f"Invalid TARGET_FOLDER '{folder}'. Must start with /Game"
        )
        return None

    return folder.rstrip("/")


# The script will look for textures in TARGET_FOLDER + "/textures"
# e.g. "/Game/MyMaterials/textures"
TEXTURES_SUBFOLDER_NAME = "textures"

# If a particular texture is NOT found, the script will set the corresponding
# weight to this DEFAULT_WEIGHT (you can change to None or 0.0 if you prefer).
DEFAULT_WEIGHT_WHEN_MISSING = 0.0

# Parameter names used in the material instances in your project.
# If your instances use different parameter names change these strings.
SCALAR_WEIGHT_PARAMS = [
    "DiffuseColorMapWeight",
    "EmissiveColorMapWeight",
    "HeightWeight",
    "MetallicWeight",
    "NormalMapWeight"
]
BUMP_BOOLEAN_PARAM = "bHasBump"   # will be written as scalar 1.0 (True)

# Texture parameter names (these are the parameter names in your material instance).
# Update if your instance uses different names.
TEXTURE_PARAM_MAP = {
    "DiffuseColorMap": ["basecolor", "albedo", "diffuse"],
    "EmissiveColorMap": ["emiss", "emissive"],
    "Height": ["height", "displacement"],
    "Metallic": ["metallic", "metalness"],
    "NormalMap": ["normal", "nrm"],
    "Roughness": ["roughness", "rough"]
}

# Name of vector parameter we will "reset" for DiffuseColor.
DIFFUSE_COLOR_PARAM = "DiffuseColor"
# ------------------------------------------------------------------

log = unreal.log
asset_lib = unreal.EditorAssetLibrary
mat_lib = unreal.MaterialEditingLibrary

def alpha_prefix(name):
    """Return alphabetic prefix of a material name (e.g. 'armor4' -> 'armor')."""
    m = re.match(r"([A-Za-z]+)", name)
    return m.group(1).lower() if m else name.lower()

def list_assets_in_folder(folder_path):
    """Return asset paths for assets directly inside folder_path (non-recursive)"""
    return asset_lib.list_assets(folder_path, recursive=False)

def load_asset(path):
    return unreal.load_asset(path)

def gather_textures_in_folder(textures_folder):
    """Return dict mapping texture name lower -> asset"""
    if not asset_lib.does_directory_exist(textures_folder):
        return {}
    texture_paths = asset_lib.list_assets(textures_folder, recursive=True)
    textures = {}
    for p in texture_paths:
        try:
            a = load_asset(p)
            # filter by texture classes (Texture2D, TextureCube, etc.)
            if isinstance(a, unreal.Texture):
                textures[a.get_name().lower()] = a
        except Exception as e:
            log("Could not load texture asset '{}': {}".format(p, e))
    return textures

def find_texture_for(base_name_fragment, keyword_list, textures_dict):
    """
    Find a texture asset in textures_dict whose name contains base_name_fragment
    and one of the keyword_list. Returns the best match or None.
    """
    base = base_name_fragment.lower()
    best = None
    for tex_name, tex_asset in textures_dict.items():
        if base in tex_name:
            for kw in keyword_list:
                if kw in tex_name:
                    # immediate best candidate
                    return tex_asset
            # record fallback if no keyword matched but base present
            best = tex_asset
    return best

def safe_set_scalar_param(instance, param_name, value):
    """Try to set a scalar parameter value on a MaterialInstanceConstant."""
    try:
        # preferred API if available
        if hasattr(mat_lib, "set_material_instance_scalar_parameter_value"):
            mat_lib.set_material_instance_scalar_parameter_value(instance, param_name, value)
            return True
        # fallback: try set_editor_property on parameter array
        if hasattr(instance, "set_editor_property"):
            # try to set via parameter overrides (not guaranteed to work generically)
            instance.set_editor_property(param_name, value)
            return True
    except Exception as e:
        log("Warning: failed to set scalar param '{}' on {} : {}".format(param_name, instance.get_name(), e))
    return False

def safe_set_texture_param(instance, param_name, texture_asset):
    """Try to set a texture parameter value on a MaterialInstanceConstant."""
    try:
        if hasattr(mat_lib, "set_material_instance_texture_parameter_value"):
            mat_lib.set_material_instance_texture_parameter_value(instance, param_name, texture_asset)
            return True
        # fallback: try instance API
        if hasattr(instance, "set_editor_property"):
            # many engine versions won't allow direct set; we try to set a property with same name
            instance.set_editor_property(param_name, texture_asset)
            return True
    except Exception as e:
        log("Warning: failed to set texture param '{}' on {} : {}".format(param_name, instance.get_name(), e))
    return False

def safe_set_global_static_switch(instance, param_name, value):
    """
    Sets a static switch parameter on a MaterialInstanceConstant **as a GLOBAL parameter**.
    Returns True on success, False on failure.
    """
    try:
        # enum value for global association
        assoc = unreal.MaterialParameterAssociation.GLOBAL_PARAMETER
        # signature: (instance, parameter_name, boolean_value, association, update_material_instance)
        # update_material_instance=True forces a recompile/update of the material instance.
        result = unreal.MaterialEditingLibrary.set_material_instance_static_switch_parameter_value(
            instance,
            param_name,
            bool(value),
            assoc,
            True
        )
        return bool(result)
    except Exception as e:
        unreal.log_warning(f"[safe_set_global_static_switch] Failed to set '{param_name}' on {instance.get_name()}: {e}")
        return False

def reset_diffuse_color(instance):
    """Attempt to reset/clear DiffuseColor override. If not possible, set to zero vector."""
    try:
        # Preferred: if MaterialEditingLibrary has a clear function (not guaranteed)
        if hasattr(mat_lib, "remove_material_instance_vector_parameter_value"):
            # Some engine builds have this helper. Try it first.
            mat_lib.remove_material_instance_vector_parameter_value(instance, DIFFUSE_COLOR_PARAM)
            return True
        # fallback: set a zero vector (RGBA all zeros)
        if hasattr(mat_lib, "set_material_instance_vector_parameter_value"):
            vec = unreal.LinearColor(0.0, 0.0, 0.0, 0.0)
            mat_lib.set_material_instance_vector_parameter_value(instance, DIFFUSE_COLOR_PARAM, vec)
            return True
        # last fallback: try property set (may not work)
        if hasattr(instance, "set_editor_property"):
            instance.set_editor_property(DIFFUSE_COLOR_PARAM, unreal.LinearColor(0.0,0.0,0.0,0.0))
            return True
    except Exception as e:
        log("Warning: could not reset DiffuseColor on {}: {}".format(instance.get_name(), e))
    return False

def process_material_asset(asset, textures_dict, textures_folder, missing_map):
    """
    asset: MaterialInstanceConstant or Material
    textures_dict: map of available textures returned by gather_textures_in_folder
    missing_map: dict mapping material_name -> list of missing texture param names (for reporting)
    """
    mat_name = asset.get_name()
    base_fragment = alpha_prefix(mat_name)
    log("Processing material: {} (base fragment: {})".format(mat_name, base_fragment))

    # If this is a material instance: set scalar and texture params on instance.
    # If it is a base Material, attempt some edits (best-effort).
    is_instance = isinstance(asset, unreal.MaterialInstanceConstant)
    is_material = isinstance(asset, unreal.Material)
    if not (is_instance or is_material):
        log("Skipping {} (not a Material/MaterialInstance)".format(mat_name))
        return

    # Set weight scalar parameters (first set them to 1.0, then if texture not found we will set to DEFAULT_WEIGHT_WHEN_MISSING)
    for p in SCALAR_WEIGHT_PARAMS:
        safe_set_scalar_param(asset, p, 1.0)

    # # Set bHasBump to True (1.0 scalar)
    # safe_set_scalar_param(asset, BUMP_BOOLEAN_PARAM, 1.0)

    # Set bHasBump as a static switch (UE 5.7)
    # only attempt this for MaterialInstanceConstant assets
    if isinstance(asset, unreal.MaterialInstanceConstant):
        ok = safe_set_global_static_switch(asset, "bHasBump", True)
        if not ok:
            unreal.log_warning(f"Could not set global static switch 'bHasBump' on {asset.get_name()}")
    else:
        unreal.log(f"Skipping global static switch set on {asset.get_name()} (not a MaterialInstanceConstant)")



    # For each expected texture param, try to find matching texture file and set it.
    missing = []
    for tex_param, keywords in TEXTURE_PARAM_MAP.items():
        tex_asset = find_texture_for(base_fragment, keywords, textures_dict)
        if tex_asset:
            ok = safe_set_texture_param(asset, tex_param, tex_asset)
            if not ok:
                log("Warning: couldn't set texture param '{}' on {}".format(tex_param, mat_name))
        else:
            # If not found, set corresponding weight param to default (if a corresponding weight exists)
            # We infer mapping: DiffuseColorMap -> DiffuseColorMapWeight etc.
            weight_name = tex_param + "Weight" if tex_param.endswith("Map") is False else tex_param + "Weight"
            # But user used names like "DiffuseColorMapWeight" so we try common matches:
            # Map param -> weight param mapping:
            mapping = {
                "DiffuseColorMap": "DiffuseColorMapWeight",
                "EmissiveColorMap": "EmissiveColorMapWeight",
                "Height": "HeightWeight",
                "Metallic": "MetallicWeight",
                "NormalMap": "NormalMapWeight",
                "Roughness": "RoughnessWeight"
            }
            weight_param = mapping.get(tex_param, weight_name)
            # set weight to default
            safe_set_scalar_param(asset, weight_param, DEFAULT_WEIGHT_WHEN_MISSING)
            missing.append(tex_param)

    # Reset DiffuseColor to default/none (best effort)
    reset_diffuse_color(asset)

    if missing:
        missing_map[mat_name] = missing

    # Mark package dirty so editor remembers changes
    try:
        package = asset.get_outer()
        unreal.EditorAssetLibrary.save_loaded_asset(asset)
    except Exception:
        pass

def main():
    log("=== Texture assigner started ===")

    TARGET_FOLDER = get_target_folder_from_args()
    if not TARGET_FOLDER:
        return

    if not asset_lib.does_directory_exist(TARGET_FOLDER):
        log("Target folder does not exist: {}".format(TARGET_FOLDER))
        return

    textures_folder = TARGET_FOLDER.rstrip("/") + "/" + TEXTURES_SUBFOLDER_NAME
    textures = gather_textures_in_folder(textures_folder)
    log("Found {} textures in {}".format(len(textures), textures_folder))

    assets = list_assets_in_folder(TARGET_FOLDER)
    # filter out folder entries that point to textures subfolder etc.
    assets = [a for a in assets if a.startswith(TARGET_FOLDER.rstrip("/")+ "/")]
    log("Found {} assets in {}".format(len(assets), TARGET_FOLDER))

    missing_map = {}
    processed_count = 0

    for asset_path in assets:
        try:
            asset = load_asset(asset_path)
            # skip textures themselves
            if isinstance(asset, unreal.Texture):
                continue
            # skip directories/invalid
            if asset is None:
                continue
            process_material_asset(asset, textures, textures_folder, missing_map)
            processed_count += 1
        except Exception as e:
            log("Error processing {}: {}".format(asset_path, e))

    log("=== Done. Processed {} assets. ===".format(processed_count))
    if missing_map:
        log("The following materials had missing textures (texture param names):")
        for mat_name, missing in missing_map.items():
            log("  {} : {}".format(mat_name, ", ".join(missing)))
    else:
        log("All textures found for processed materials.")

if __name__ == "__main__":
    main()
