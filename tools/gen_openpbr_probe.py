"""OpenPBR 1.1.2 parity probe suite generator (checker rig + one hero per scene).

Emits the parity-probe scenes into the Aether assets directory using the LINKED
scene format: the hero is the shared shader_ball.obj addressed with per-OBJ-group
material overrides (materials = { Group = "Mat" }) - no asset is copied or
duplicated. The suite's own new assets are the sweep rig (sweep.obj), the checker
texture (checker.png) and the probe materials library.

Rig: one bent-plane checker sweep (base plate + background), one shaderball hero
carrying the material under test on BallSurface with a neutral plastic on the
base/inner groups. One material per scene (isolation) x 4 lighting configs
(IBL on/off x analytic on/off) + the pure-IBL calibration scenes.

Usage:
  python gen_openpbr_probe.py [assets_dir]      # default: the Aether assets dir
"""
import math
import os
import sys

# The repository root is the parent of tools/, the directory of this script.
AETHER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(AETHER, "assets")
MATLIB = "probe.materials.toml"
ENV = "bonifacio_aragon_stairs.exr"  # assets-dir linked (resolved scene dir, then assets)
os.makedirs(OUT, exist_ok=True)

# OBJ group names of the shared shader_ball.obj (BaseTop/BaseStem/BaseFoot/BallInner/BallSurface):
# the hero material rides BallSurface; the base + inner stay neutral (standard probe practice).
BALL_SURFACE = "BallSurface"
NEUTRAL_GROUPS = ("BaseTop", "BaseStem", "BaseFoot", "BallInner")


# ── checker texture: sharp 2x2 checker (256px, 128px tiles -> crisp edges) ────
from PIL import Image  # noqa: E402

N = 256
img = Image.new("RGB", (N, N))
px = img.load()
for y in range(N):
    for x in range(N):
        v = 235 if ((x * 2 // N) + (y * 2 // N)) % 2 == 0 else 55
        px[x, y] = (v, v, v)
img.save(os.path.join(OUT, "checker.png"))

# ── studio sweep: ONE bent plane (flat floor -> circular bend -> backdrop) ────
# UVs use true arc-length so checker squares are exactly square in world space.
verts, uvs, faces = [], [], []
NX, D, R, H = 32, 26.0, 10.0, 50.0
W, S = 70.0, 4.0  # width; one checker square = S/2 = 2 world units
NZ = 48
total_arc = D + R * math.pi / 2 + (H - R)
for j in range(NZ + 1):
    arc = (j / NZ) * total_arc
    if arc < D:  # flat floor
        y, z = 0.0, arc - D
    elif arc < D + R * math.pi / 2:  # circular bend
        th = (arc - D) / R
        y, z = R * (1 - math.cos(th)), R * math.sin(th)
    else:  # vertical backdrop
        y, z = R + (arc - D - R * math.pi / 2), R
    for i in range(NX + 1):
        x = (i / NX - 0.5) * W
        verts.append((x, y, z))
        uvs.append((x / S, arc / S))
for j in range(NZ):
    for i in range(NX):
        a = j * (NX + 1) + i
        b = a + 1
        c = a + (NX + 1)
        d = c + 1
        faces += [(a, c, d), (a, d, b)]
with open(os.path.join(OUT, "probe_sweep.obj"), "w") as f:
    for vv in verts:
        f.write(f"v {vv[0]:.6f} {vv[1]:.6f} {vv[2]:.6f}\n")
    for uv in uvs:
        f.write(f"vt {uv[0]:.6f} {uv[1]:.6f}\n")
    for t in faces:
        f.write(f"f {t[0]+1}/{t[0]+1} {t[1]+1}/{t[1]+1} {t[2]+1}/{t[2]+1}\n")

# ── OpenPBR 1.1.2 permutations: single-parameter, then combinations ───────────
SINGLE = [
    ("s_base_diffuse", {"base_color": [0.8, 0.1, 0.1]}),
    ("s_base_diffuse_rough", {"base_color": [0.8, 0.8, 0.8], "base_diffuse_roughness": 0.8}),
    ("s_metal", {"base_metalness": 1.0, "base_color": [1.0, 0.766, 0.336], "specular_roughness": 0.1}),
    ("s_metal_rough", {"base_metalness": 1.0, "base_color": [0.9, 0.9, 0.9], "specular_roughness": 0.5}),
    ("s_spec_weight", {"specular_weight": 1.0, "specular_ior": 1.5, "specular_color": [0.8, 0.8, 1.0], "base_color": [0.8, 0.1, 0.1]}),
    ("s_spec_rough", {"specular_roughness": 0.5, "specular_ior": 1.5, "base_color": [0.8, 0.1, 0.1]}),
    ("s_spec_ior", {"specular_ior": 1.5, "base_color": [0.8, 0.1, 0.1]}),
    ("s_trans_thinwall", {"transmission_weight": 1.0, "transmission_color": [0.2, 1.0, 0.2], "specular_ior": 1.5, "geometry_thin_walled": True}),
    ("s_trans_volume", {"transmission_weight": 1.0, "transmission_color": [0.2, 0.4, 1.0], "transmission_depth": 1.0, "specular_ior": 1.5}),
    ("s_trans_saturated", {"transmission_weight": 1.0, "transmission_color": [0.498, 1.0, 0.05], "specular_ior": 1.1, "geometry_thin_walled": True}),
    ("s_subsurface", {"subsurface_weight": 1.0, "subsurface_color": [1.0, 0.8, 0.6], "subsurface_radius": 1.0, "base_color": [1.0, 0.8, 0.6]}),
    ("s_coat", {"coat_weight": 1.0, "coat_roughness": 0.1, "coat_ior": 1.5, "base_color": [0.5, 0.1, 0.1]}),
    ("s_fuzz", {"fuzz_weight": 1.0, "fuzz_color": [0.8, 0.8, 0.8], "fuzz_roughness": 0.5, "base_color": [0.5, 0.1, 0.1]}),
    ("s_thinfilm", {"base_metalness": 1.0, "base_color": [1.0, 0.766, 0.336], "thin_film_weight": 1.0, "thin_film_thickness": 0.5, "thin_film_ior": 1.5, "specular_roughness": 0.1}),
    ("s_emission", {"emission_color": [1.0, 0.8, 0.2], "emission_luminance": 5.0, "base_color": [0.1, 0.1, 0.1]}),
    ("s_thinwall_sss", {"geometry_thin_walled": True, "subsurface_weight": 1.0, "subsurface_color": [0.8, 0.2, 0.2], "base_color": [0.8, 0.2, 0.2]}),
    ("s_aniso", {"base_metalness": 1.0, "base_color": [0.9, 0.9, 0.9], "specular_roughness": 0.3, "specular_roughness_anisotropy": 0.9}),
    ("s_opacity", {"geometry_opacity": 0.5, "base_color": [0.8, 0.2, 0.2]}),
]
COMBO = [
    ("c_green_bottle", {"transmission_weight": 1.0, "transmission_color": [0.498, 1.0, 0.05], "specular_ior": 1.1, "geometry_thin_walled": True, "coat_weight": 1.0, "coat_ior": 1.7, "coat_roughness": 0.33, "coat_color": [0.468, 1.0, 0.468]}),
    ("c_metal_aniso_rough", {"base_metalness": 1.0, "base_color": [0.9, 0.9, 0.9], "specular_roughness": 0.4, "specular_roughness_anisotropy": 0.8, "specular_color": [1.0, 0.8, 0.6]}),
    ("c_emission_coat_fuzz", {"emission_color": [1.0, 0.6, 0.2], "emission_luminance": 4.0, "coat_weight": 1.0, "coat_roughness": 0.2, "fuzz_weight": 1.0, "fuzz_roughness": 0.5, "base_color": [0.4, 0.1, 0.1]}),
    ("c_sss_coat", {"subsurface_weight": 1.0, "subsurface_color": [1.0, 0.5, 0.4], "subsurface_radius": 1.5, "coat_weight": 1.0, "coat_roughness": 0.15, "base_color": [1.0, 0.5, 0.4]}),
    ("c_trans_coat_fuzz", {"transmission_weight": 1.0, "transmission_color": [0.3, 0.7, 1.0], "geometry_thin_walled": True, "coat_weight": 1.0, "coat_ior": 1.5, "fuzz_weight": 1.0, "fuzz_roughness": 0.4, "specular_ior": 1.5}),
    ("c_thinfilm_metal_rough", {"base_metalness": 1.0, "base_color": [1.0, 0.766, 0.336], "specular_roughness": 0.35, "thin_film_weight": 1.0, "thin_film_thickness": 0.6, "thin_film_ior": 1.6}),
    ("c_spec_trans_coat", {"specular_weight": 1.0, "specular_ior": 1.45, "transmission_weight": 0.8, "transmission_color": [0.4, 0.9, 0.6], "geometry_thin_walled": True, "coat_weight": 1.0, "coat_roughness": 0.1}),
    ("c_diffuse_metal_mix", {"base_metalness": 0.5, "base_color": [0.8, 0.2, 0.2], "specular_roughness": 0.3, "specular_ior": 1.5}),
]
PERMS = SINGLE + COMBO


def fmt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(repr(float(x)) for x in v) + "]"
    return str(v)


# ── materials library (flat name, assets-dir convention) ─────────────────────
with open(os.path.join(OUT, MATLIB), "w") as f:
    f.write('model = "openpbr"\ncolorspace = "lin_rec709_scene"\n\n')
    f.write("# Probe rig: checkered sweep (reads reflections/refractions) + neutral hero base.\n")
    f.write("[CheckerRig]\nbase_color = [1.0, 1.0, 1.0]\nmap_base_color = \"checker.png\"\nmap_base_color_colorspace = \"srgb_rec709_scene\"\nspecular_roughness = 0.4\n\n")
    f.write("[NeutralPlastic]\nbase_color = [0.8, 0.8, 0.8]\nspecular_roughness = 0.4\n\n")
    for name, params in PERMS:
        f.write(f"[{name}]\n")
        for k, v in params.items():
            f.write(f"{k} = {fmt(v)}\n")
        f.write("\n")


def hero_group_materials(hero_mat):
    """Per-OBJ-group override: the test material on BallSurface, neutral elsewhere."""
    parts = [f'{BALL_SURFACE} = "{hero_mat}"']
    parts += [f'{g} = "NeutralPlastic"' for g in NEUTRAL_GROUPS]
    return "materials = { " + ", ".join(parts) + " }"


# ── scenes: one material x one lighting config each (full isolation) ─────────
LIGHTS = {"ibl_only": (True, False), "analytic_only": (False, True), "both": (True, True), "neither": (False, False)}

for cfg, (ibl, analytic) in LIGHTS.items():
    # calibration rig (checker only) - the base-reflectance + lighting baseline
    lines = [f'material_libraries = ["{MATLIB}"]\n', "[render]\nsamples_per_pixel = 256\nmax_depth = 12\nworking_color_space = \"lin_rec709_scene\"\n"]
    if ibl:
        lines.append(f'environment_map = "{ENV}"\n')
    lines.append("environment_unit_nits = 1.0\n")
    lines.append("[camera]\ntranslate = [0.0, 3.5, -13.0]\nrotate_x = -8.0\nrotate_y = 180.0\nvertical_field_of_view = 50.0\nev100 = 0.0\nexposure_compensation_ev = 0.0\nfocus_distance = 13.0\n")
    lines.append('[tonemap]\ntonomapper = "aces"\n\n')
    lines.append('[[mesh]]\nname = "sweep"\npath = "probe_sweep.obj"\n\n')
    lines.append('[[instance]]\nid = "sweep"\nmesh = "sweep"\nmaterial = "CheckerRig"\n')
    if analytic:
        lines.append('\n[[light]]\nname = "Key"\ntype = "rect"\ntranslate = [0.0, 11.0, -10.0]\nrotate_x = -140.0\ncolor = [1.0, 0.95, 0.9]\nintensity = 60.0\nunit = "nit"\nhalf_extents = [4.0, 4.0]\n')
    with open(os.path.join(OUT, f"probe_calibration__{cfg}.scene.toml"), "w") as f:
        f.writelines(lines)

    # one hero scene per material (isolation) under this lighting config
    for name, _ in PERMS:
        lines = [f'material_libraries = ["{MATLIB}"]\n', "[render]\nsamples_per_pixel = 256\nmax_depth = 12\nworking_color_space = \"lin_rec709_scene\"\n"]
        if ibl:
            lines.append(f'environment_map = "{ENV}"\n')
        lines.append("environment_unit_nits = 1.0\n")
        lines.append("[camera]\ntranslate = [0.0, 3.5, -13.0]\nrotate_x = -8.0\nrotate_y = 180.0\nvertical_field_of_view = 50.0\nev100 = 0.0\nexposure_compensation_ev = 0.0\nfocus_distance = 13.0\n")
        lines.append('[tonemap]\ntonomapper = "aces"\n\n')
        lines.append('[[mesh]]\nname = "sweep"\npath = "probe_sweep.obj"\n\n')
        lines.append('[[mesh]]\nname = "hero"\npath = "shader_ball.obj"\n\n')
        lines.append('[[instance]]\nid = "sweep"\nmesh = "sweep"\nmaterial = "CheckerRig"\n\n')
        lines.append(f'[[instance]]\nid = "hero"\nmesh = "hero"\nrotate_y = 180.0\nscale = [2.0, 2.0, 2.0]\n{hero_group_materials(name)}\n')
        if analytic:
            lines.append('\n[[light]]\nname = "Key"\ntype = "rect"\ntranslate = [0.0, 11.0, -10.0]\nrotate_x = -140.0\ncolor = [1.0, 0.95, 0.9]\nintensity = 60.0\nunit = "nit"\nhalf_extents = [4.0, 4.0]\n')
        with open(os.path.join(OUT, f"probe_{name}__{cfg}.scene.toml"), "w") as f:
            f.writelines(lines)

# pure-IBL calibration (no geometry at all) - the alignment baseline scene
with open(os.path.join(OUT, "probe_env_only.scene.toml"), "w") as f:
    f.write('material_libraries = []\n[render]\nsamples_per_pixel = 4\nmax_depth = 1\nworking_color_space = "lin_rec709_scene"\n')
    f.write(f'environment_map = "{ENV}"\nenvironment_unit_nits = 1.0\n')
    f.write("[camera]\ntranslate = [0.0, 0.0, 0.0]\nrotate_x = 0.0\nrotate_y = 0.0\nvertical_field_of_view = 90.0\nev100 = 0.0\nexposure_compensation_ev = 0.0\nfocus_distance = 10.0\n")
    f.write('[tonemap]\ntonomapper = "aces"\n')

print(f"wrote probe suite into {OUT}:")
print(f"  probe_sweep.obj, checker.png, {MATLIB}")
print("  probe_calibration__<4 lighting>.scene.toml + probe_env_only.scene.toml")
print(f"  {len(PERMS)} materials x {len(LIGHTS)} lighting = {len(PERMS) * len(LIGHTS)} probe scenes (linked shader_ball.obj, per-group materials)")
