
from pyscript import window, document
from pyodide.ffi import create_proxy, to_js
import math
import random

from core.config import (
    CONFIG,
    PLAYER_HALF_W,
    PLAYER_HEIGHT,
    EYE_HEIGHT
)

from world.textures import load_textures
from world.generation import generate_world_blocks
from world.chunks import build_chunks, chunk_coords

THREE = window.THREE


def js_obj(py_dict):
    return to_js(py_dict, dict_converter=window.Object.fromEntries)


Block_Action_delay = 0.04

# Crouching settings.
CROUCH_EYE_HEIGHT = 1.27
CROUCH_PLAYER_HEIGHT = 1.5
CROUCH_SPEED_MULTIPLIER = 0.3
CROUCH_MIN_SUPPORT_FRACTION = 0.10


# ==========================================
# 1. GAME STATE
# ==========================================

player = {
    "x": 0.0, "y": 4.0, "z": 0.0,
    "vy": 0.0, "yaw": 0.0, "pitch": 0.0,
    "grounded": False,
    "crouching": False,
    "selected_block": "grass",
}

keys = set()
held_buttons = set()
block_action_timer = 0.0

world_blocks = {}
chunk_meshes = []
mesh_blocks = {}

blocks_by_chunk = {}
column_tops = {}


# ==========================================
# 2. SCENE, CAMERA & RENDERER
# ==========================================

scene = THREE.Scene.new()
scene.background = THREE.Color.new(CONFIG["sky_color"])
scene.fog = THREE.Fog.new(
    CONFIG["sky_color"],
    CONFIG["fog_near"],
    CONFIG["fog_far"]
)

camera = THREE.PerspectiveCamera.new(
    75,
    window.innerWidth / window.innerHeight,
    0.1,
    1000
)
camera.rotation.order = "YXZ"

renderer = THREE.WebGLRenderer.new(
    js_obj({"antialias": False})
)
renderer.setSize(window.innerWidth, window.innerHeight)
renderer.setPixelRatio(window.devicePixelRatio)
document.body.appendChild(renderer.domElement)

ambient = THREE.AmbientLight.new(
    0xffffff,
    CONFIG["day_ambient"]
)
scene.add(ambient)

sun = THREE.DirectionalLight.new(
    0xffffff,
    CONFIG["day_sun"]
)
sun.position.set(20, 40, 15)
scene.add(sun)

day_time = CONFIG["start_time"] % 1.0


# ==========================================
# 3. TEXTURES
# ==========================================

TEXTURES = load_textures()

grass_top_tex = TEXTURES["grass_top"]
grass_side_tex = TEXTURES["grass_side"]
dirt_tex = TEXTURES["dirt"]
stone_tex = TEXTURES["stone"]
cobblestone_tex = TEXTURES["cobblestone"]
oak_log_top_tex = TEXTURES.get("oak_log_top", stone_tex)
oak_log_tex = TEXTURES.get("oak_log", dirt_tex)
oak_planks_tex = TEXTURES.get("oak_planks", dirt_tex)
oak_leaves_tex = TEXTURES.get("oak_leaves", grass_top_tex)


# ==========================================
# 4. BLOCK GEOMETRY & MATERIALS
# ==========================================

def create_shaded_box():
    """Creates a 1x1x1 box with Minecraft's directional face brightness."""
    geo = THREE.BoxGeometry.new(1, 1, 1)

    face_shades = [0.6, 0.6, 1.0, 0.5, 0.8, 0.8]
    colors = []

    for shade in face_shades:
        for _ in range(4):
            colors.extend([shade, shade, shade])

    color_array = window.Float32Array.new(to_js(colors))
    geo.setAttribute("color", THREE.BufferAttribute.new(color_array, 3))

    return geo


box_geo = create_shaded_box()

MATERIALS = {
    "grass": to_js([
        THREE.MeshLambertMaterial.new(js_obj({"map": grass_side_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": grass_side_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": grass_top_tex, "color": 0x91BD59, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": dirt_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": grass_side_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": grass_side_tex, "vertexColors": True})),
    ]),
    "dirt": THREE.MeshLambertMaterial.new(js_obj({"map": dirt_tex, "vertexColors": True})),
    "stone": THREE.MeshLambertMaterial.new(js_obj({"map": stone_tex, "vertexColors": True})),
    "cobblestone": THREE.MeshLambertMaterial.new(js_obj({"map": cobblestone_tex, "vertexColors": True})),
    "oak_log": to_js([
        THREE.MeshLambertMaterial.new(js_obj({"map": oak_log_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": oak_log_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": oak_log_top_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": oak_log_top_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": oak_log_tex, "vertexColors": True})),
        THREE.MeshLambertMaterial.new(js_obj({"map": oak_log_tex, "vertexColors": True})),
    ]),
    "oak_planks": THREE.MeshLambertMaterial.new(js_obj({"map": oak_planks_tex, "vertexColors": True})),
    "oak_leaves": THREE.MeshLambertMaterial.new(js_obj({
        "map": oak_leaves_tex,
        "color": 0x48B518,
        "alphaTest": 0.5,
        "vertexColors": True,
    })),
}


# ==========================================
# 5. VOXEL WORLD & CHUNKS
# ==========================================

def rebuild_chunks():
    global chunk_meshes, mesh_blocks

    for mesh in chunk_meshes:
        scene.remove(mesh)

    chunk_meshes = []
    mesh_blocks = {}

    chunk_meshes, mesh_blocks = build_chunks(
        world_blocks,
        CONFIG["chunk_size"],
        MATERIALS,
        box_geo,
        THREE
    )

    for mesh in chunk_meshes:
        scene.add(mesh)


def rebuild_chunk(cx, cz):
    global chunk_meshes, mesh_blocks

    remaining_meshes = []

    for mesh in chunk_meshes:
        mesh_id = str(mesh.uuid)
        positions = mesh_blocks.get(mesh_id, [])

        if positions:
            first_x, first_y, first_z = positions[0]

            old_cx, old_cz = chunk_coords(
                first_x,
                first_z,
                CONFIG["chunk_size"]
            )

            if old_cx == cx and old_cz == cz:
                scene.remove(mesh)
                mesh_blocks.pop(mesh_id, None)
                continue

        remaining_meshes.append(mesh)

    chunk_meshes = remaining_meshes

    chunk_blocks = dict(blocks_by_chunk.get((cx, cz), {}))

    if chunk_blocks:
        new_meshes, new_mesh_blocks = build_chunks(
            chunk_blocks,
            CONFIG["chunk_size"],
            MATERIALS,
            box_geo,
            THREE
        )

        for mesh in new_meshes:
            scene.add(mesh)

        chunk_meshes.extend(new_meshes)
        mesh_blocks.update(new_mesh_blocks)


def add_block(x, y, z, b_type):
    position = (int(x), int(y), int(z))

    if position in world_blocks:
        return

    world_blocks[position] = b_type

    cx, cz = chunk_coords(
        position[0],
        position[2],
        CONFIG["chunk_size"]
    )
    blocks_by_chunk.setdefault((cx, cz), {})[position] = b_type

    column_key = (position[0], position[2])
    current_top = column_tops.get(column_key)

    if current_top is None or position[1] > current_top:
        column_tops[column_key] = position[1]

    rebuild_chunk(cx, cz)


def remove_block(x, y, z):
    position = (int(x), int(y), int(z))

    if position not in world_blocks:
        return

    del world_blocks[position]

    cx, cz = chunk_coords(
        position[0],
        position[2],
        CONFIG["chunk_size"]
    )

    chunk_blocks = blocks_by_chunk.get((cx, cz))

    if chunk_blocks is not None:
        chunk_blocks.pop(position, None)

        if not chunk_blocks:
            blocks_by_chunk.pop((cx, cz), None)

    column_key = (position[0], position[2])

    if column_tops.get(column_key) == position[1]:
        new_top = None

        for check_y in range(position[1] - 1, -129, -1):
            if (position[0], check_y, position[2]) in world_blocks:
                new_top = check_y
                break

        if new_top is None:
            column_tops.pop(column_key, None)
        else:
            column_tops[column_key] = new_top

    rebuild_chunk(cx, cz)


# Generate terrain.
block_radius = (
    CONFIG["world_chunk_radius"]
    * CONFIG["chunk_size"]
)

for x, y, z, block_type in generate_world_blocks(block_radius):
    position = (x, y, z)
    world_blocks[position] = block_type

    cx, cz = chunk_coords(
        x,
        z,
        CONFIG["chunk_size"]
    )
    blocks_by_chunk.setdefault((cx, cz), {})[position] = block_type


# Build the height map once after terrain generation.
for (x, y, z) in world_blocks:
    key = (x, z)

    if key not in column_tops or y > column_tops[key]:
        column_tops[key] = y


rebuild_chunks()


# Block selection outline.
edges = THREE.EdgesGeometry.new(
    THREE.BoxGeometry.new(1.005, 1.005, 1.005)
)

outline = THREE.LineSegments.new(
    edges,
    THREE.LineBasicMaterial.new(
        js_obj({"color": 0x000000})
    )
)

outline.visible = False
scene.add(outline)


# ==========================================
# 6. COLLISION HELPERS
# ==========================================

def get_current_eye_height():
    return CROUCH_EYE_HEIGHT if player["crouching"] else EYE_HEIGHT


def get_player_aabb(px, py, pz, crouching=None):
    if crouching is None:
        crouching = player["crouching"]

    eye_height = CROUCH_EYE_HEIGHT if crouching else EYE_HEIGHT
    body_height = CROUCH_PLAYER_HEIGHT if crouching else PLAYER_HEIGHT
    feet_y = py - eye_height

    return (
        px - PLAYER_HALF_W,
        px + PLAYER_HALF_W,
        feet_y,
        feet_y + body_height,
        pz - PLAYER_HALF_W,
        pz + PLAYER_HALF_W,
    )


def box_intersects_block(aabb, bx, by, bz):
    min_x, max_x, min_y, max_y, min_z, max_z = aabb

    # Ignore microscopic overlaps caused by floating-point rounding.
    epsilon = 0.000001

    return (
        max_x > bx - 0.5 + epsilon
        and min_x < bx + 0.5 - epsilon
        and max_y > by - 0.5 + epsilon
        and min_y < by + 0.5 - epsilon
        and max_z > bz - 0.5 + epsilon
        and min_z < bz + 0.5 - epsilon
    )


def collides_with_world(px, py, pz, crouching=None):
    aabb = get_player_aabb(px, py, pz, crouching)

    min_x, max_x, min_y, max_y, min_z, max_z = aabb

    for bx in range(
        math.floor(min_x + 0.5),
        math.floor(max_x + 0.5) + 1
    ):
        for by in range(
            math.floor(min_y + 0.5),
            math.floor(max_y + 0.5) + 1
        ):
            for bz in range(
                math.floor(min_z + 0.5),
                math.floor(max_z + 0.5) + 1
            ):
                if (
                    (bx, by, bz) in world_blocks
                    and box_intersects_block(aabb, bx, by, bz)
                ):
                    return True

    return False


def set_crouching(should_crouch):
    """Changes stance while keeping the player's feet at the same height."""

    if should_crouch:
        if player["crouching"]:
            return

        feet_y = player["y"] - EYE_HEIGHT
        player["crouching"] = True
        player["y"] = feet_y + CROUCH_EYE_HEIGHT
        return

    if not player["crouching"]:
        return

    feet_y = player["y"] - CROUCH_EYE_HEIGHT
    standing_y = feet_y + EYE_HEIGHT

    # Do not stand up if a ceiling or another block occupies the standing space.
    if not collides_with_world(
        player["x"],
        standing_y,
        player["z"],
        crouching=False
    ):
        player["crouching"] = False
        player["y"] = standing_y


def get_floor_support_y(px, py, pz, crouching=None, tolerance=0.10):
    """Finds a block directly supporting a positive area of the player's footprint."""

    if crouching is None:
        crouching = player["crouching"]

    eye_height = CROUCH_EYE_HEIGHT if crouching else EYE_HEIGHT
    feet_y = py - eye_height

    # Find the nearest block whose top could support the player's feet.
    block_y = int(round(feet_y - 0.5))
    block_top = block_y + 0.5

    if abs(feet_y - block_top) > tolerance:
        return None

    aabb = get_player_aabb(px, py, pz, crouching)
    min_x, max_x, _, _, min_z, max_z = aabb

    epsilon = 0.000001

    min_block_x = math.floor(min_x + 0.5)
    max_block_x = math.floor(max_x + 0.5)
    min_block_z = math.floor(min_z + 0.5)
    max_block_z = math.floor(max_z + 0.5)

    for bx in range(min_block_x, max_block_x + 1):
        overlap_x = min(max_x, bx + 0.5) - max(min_x, bx - 0.5)

        if overlap_x <= epsilon:
            continue

        for bz in range(min_block_z, max_block_z + 1):
            overlap_z = min(max_z, bz + 0.5) - max(min_z, bz - 0.5)

            if overlap_z <= epsilon:
                continue

            if (bx, block_y, bz) in world_blocks:
                return block_y

    return None


def get_ground_support_fraction(px, py, pz):
    """Return the fraction of the player's footprint supported at floor level."""

    support_y = get_floor_support_y(px, py, pz)

    if support_y is None:
        return 0.0

    aabb = get_player_aabb(px, py, pz)
    min_x, max_x, _, _, min_z, max_z = aabb

    footprint_area = (max_x - min_x) * (max_z - min_z)

    if footprint_area <= 0:
        return 0.0

    epsilon = 0.0001

    min_block_x = math.floor(min_x + 0.5 - epsilon)
    max_block_x = math.floor(max_x + 0.5 + epsilon)
    min_block_z = math.floor(min_z + 0.5 - epsilon)
    max_block_z = math.floor(max_z + 0.5 + epsilon)

    supported_area = 0.0

    for bx in range(min_block_x, max_block_x + 1):
        overlap_x = min(max_x, bx + 0.5) - max(min_x, bx - 0.5)

        if overlap_x <= 0:
            continue

        for bz in range(min_block_z, max_block_z + 1):
            if (bx, support_y, bz) not in world_blocks:
                continue

            overlap_z = min(max_z, bz + 0.5) - max(min_z, bz - 0.5)

            if overlap_z > 0:
                supported_area += overlap_x * overlap_z

    return max(
        0.0,
        min(1.0, supported_area / footprint_area)
    )


def has_ground_support(px, py, pz):
    """Return True when at least the configured footprint fraction is supported."""

    return (
        get_ground_support_fraction(px, py, pz)
        >= CROUCH_MIN_SUPPORT_FRACTION
    )


# ==========================================
# 7. FAST SAFE SPAWN SEARCH
# ==========================================

def find_safe_spawn(target_x, target_y, target_z):
    checked = set()
    base_x = round(target_x)
    base_z = round(target_z)

    # There are exactly 317 integer positions in this circle.
    while len(checked) < 317:
        dx = random.randint(-10, 10)
        dz = random.randint(-10, 10)

        if dx * dx + dz * dz > 100:
            continue

        if (dx, dz) in checked:
            continue

        checked.add((dx, dz))

        x = base_x + dx
        z = base_z + dz

        top = column_tops.get((x, z))

        if top is not None:
            return (
                x,
                top + 0.5 + EYE_HEIGHT,
                z
            )

    return target_x, target_y, target_z


# Set initial spawn on solid ground.
player["x"], player["y"], player["z"] = find_safe_spawn(0.0, 5.0, 0.0)
player["grounded"] = True


# ==========================================
# 8. UI
# ==========================================

document.getElementById("loading").style.display = "none"


def create_ui_element(tag, text, css_text):
    el = document.createElement(tag)
    el.textContent = text
    el.style.cssText = css_text
    document.body.appendChild(el)
    return el


hud_el = create_ui_element(
    "div",
    "Click screen to play • WASD Move • Space Jump • Shift Crouch • "
    "Hold Left-Click Break • Hold Right-Click Place • E Inventory • F Full Screen",
    "position:fixed; top:14px; left:14px; color:white; "
    "background:rgba(0,0,0,0.55); padding:10px 14px; "
    "border-radius:8px; font-size:14px; z-index:10; "
    "pointer-events:none;"
)

fs_btn = create_ui_element(
    "button",
    "⛶ Full Screen",
    "position:fixed; top:14px; right:14px; color:white; "
    "background:rgba(0,0,0,0.65); "
    "border:1px solid rgba(255,255,255,0.3); "
    "padding:8px 14px; border-radius:8px; "
    "font-size:14px; cursor:pointer; z-index:10;"
)

crosshair_el = create_ui_element(
    "img",
    "",
    "position:fixed; top:50%; left:50%; width:24px; height:24px; "
    "transform:translate(-50%,-50%); pointer-events:none; "
    "z-index:15; image-rendering:pixelated;"
)

crosshair_el.src = "textures/crosshair.png"


# ==========================================
# 8A. INVENTORY, HOTBAR & 2x2 CRAFTING
# ==========================================

ITEM_ICONS = {
    "grass": "textures/grass_top.png",
    "dirt": "textures/dirt.png",
    "stone": "textures/stone.png",
    "cobblestone": "textures/cobblestone.png",
    "oak_log": "textures/oak_log.png",
    "oak_planks": "textures/oak_planks.png",
    "oak_leaves": "textures/oak_leaves.png",
}

MAX_STACK = 64

inventory = [None] * 36

inventory[0] = {"item": "grass", "count": 16}
inventory[1] = {"item": "dirt", "count": 16}
inventory[2] = {"item": "stone", "count": 16}
inventory[3] = {"item": "cobblestone", "count": 16}
inventory[4] = {"item": "oak_log", "count": 32}
inventory[5] = {"item": "oak_planks", "count": 64}
inventory[6] = {"item": "oak_leaves", "count": 64}

craft_grid = [None, None, None, None]
craft_output = None
cursor_item = None
inventory_open = False
selected_slot = 0


def give_item(item_name, amount=1):
    """Adds items to existing stacks first, then empty slots."""

    remaining = amount

    for slot in inventory:
        if slot and slot["item"] == item_name and slot["count"] < MAX_STACK:
            space = MAX_STACK - slot["count"]
            add = min(space, remaining)
            slot["count"] += add
            remaining -= add

            if remaining == 0:
                refresh_inventory_ui()
                return True

    for i in range(36):
        if inventory[i] is None:
            add = min(MAX_STACK, remaining)
            inventory[i] = {"item": item_name, "count": add}
            remaining -= add

            if remaining == 0:
                refresh_inventory_ui()
                return True

    refresh_inventory_ui()
    return remaining == 0


def consume_selected_item():
    """Consumes 1 block from the active hotbar slot."""

    slot = inventory[selected_slot]

    if slot is None:
        return

    slot["count"] -= 1

    if slot["count"] <= 0:
        inventory[selected_slot] = None

    refresh_inventory_ui()


def update_crafting_recipe():
    """Checks 2x2 crafting grid recipes."""

    global craft_output

    filled = [s for s in craft_grid if s is not None]

    if (
        len(filled) == 1
        and filled[0]["item"] == "oak_log"
        and filled[0]["count"] >= 1
    ):
        craft_output = {"item": "oak_planks", "count": 4}
    else:
        craft_output = None


def craft_one():
    """Consumes 1 item from each occupied crafting slot and puts result on cursor."""

    global cursor_item

    if craft_output is None:
        return

    if cursor_item is None:
        cursor_item = {
            "item": craft_output["item"],
            "count": craft_output["count"]
        }

    elif (
        cursor_item["item"] == craft_output["item"]
        and cursor_item["count"] + craft_output["count"] <= MAX_STACK
    ):
        cursor_item["count"] += craft_output["count"]

    else:
        return

    for i in range(4):
        if craft_grid[i] is not None:
            craft_grid[i]["count"] -= 1

            if craft_grid[i]["count"] <= 0:
                craft_grid[i] = None

    update_crafting_recipe()
    refresh_inventory_ui()


# --- Bottom HUD Hotbar ---
hotbar_el = create_ui_element(
    "div",
    "",
    "position:fixed; bottom:12px; left:50%; "
    "transform:translateX(-50%); "
    "width:546px; height:66px; "
    "background:url('textures/hotbar.png') "
    "center/100% 100% no-repeat; "
    "z-index:20; pointer-events:none; image-rendering:pixelated;"
)

hotbar_slots = []

for i in range(9):
    slot = document.createElement("div")

    slot.style.cssText = (
        f"position:absolute; left:{i * 60 + 3}px; "
        "top:3px; width:60px; height:60px; "
        "display:flex; align-items:center; "
        "justify-content:center;"
    )

    hotbar_el.appendChild(slot)
    hotbar_slots.append(slot)


selection_el = document.createElement("img")
selection_el.src = "textures/hotbar_selection.png"

selection_el.style.cssText = (
    "position:absolute; width:72px; height:69px; "
    "top:-1px; left:-1px; "
    "image-rendering:pixelated; pointer-events:none;"
)

hotbar_el.appendChild(selection_el)


# --- Inventory Overlay ---
SCALE = 3

inv_overlay = create_ui_element(
    "div",
    "",
    "display:none; position:fixed; inset:0; "
    "background:rgba(0,0,0,0.65); z-index:40; "
    "align-items:center; justify-content:center;"
)

inv_panel = document.createElement("div")

inv_panel.style.cssText = (
    f"position:relative; width:{176 * SCALE}px; height:{166 * SCALE}px; "
    "background-image:url('textures/inventory.png'); "
    f"background-size:{256 * SCALE}px {256 * SCALE}px; "
    "background-position:0 0; background-repeat:no-repeat; "
    "image-rendering:pixelated; user-select:none;"
)

inv_overlay.appendChild(inv_panel)


cursor_el = create_ui_element(
    "div",
    "",
    "display:none; position:fixed; width:48px; height:48px; "
    "pointer-events:none; z-index:60; transform:translate(-50%,-50%);"
)


def make_positioned_slot(base_x, base_y):
    box = document.createElement("div")

    box.style.cssText = (
        f"position:absolute; left:{base_x * SCALE}px; top:{base_y * SCALE}px; "
        f"width:{16 * SCALE}px; height:{16 * SCALE}px; "
        "display:flex; align-items:center; justify-content:center; "
        "cursor:pointer;"
    )

    return box


def render_stack_into(container, stack, size=44):
    container.innerHTML = ""

    if stack is None:
        return

    img = document.createElement("img")
    img.src = ITEM_ICONS[stack["item"]]
    img.style.cssText = (
        f"width:{size}px; height:{size}px; "
        "image-rendering:pixelated; pointer-events:none;"
    )

    container.appendChild(img)

    if stack["count"] > 1:
        badge = document.createElement("span")
        badge.textContent = str(stack["count"])

        badge.style.cssText = (
            "position:absolute; bottom:-2px; right:1px; "
            "color:white; font-family:monospace; font-weight:bold; "
            "font-size:14px; text-shadow:2px 2px 0 #3F3F3F; "
            "pointer-events:none;"
        )

        container.appendChild(badge)


def handle_slot_click(container_list, idx, button, is_crafting=False):
    global cursor_item

    slot = container_list[idx]

    if button == 0:
        if cursor_item is None and slot is not None:
            cursor_item = slot
            container_list[idx] = None

        elif cursor_item is not None and slot is None:
            container_list[idx] = cursor_item
            cursor_item = None

        elif cursor_item is not None and slot is not None:
            if cursor_item["item"] == slot["item"]:
                space = MAX_STACK - slot["count"]
                move = min(space, cursor_item["count"])

                slot["count"] += move
                cursor_item["count"] -= move

                if cursor_item["count"] <= 0:
                    cursor_item = None

            else:
                container_list[idx], cursor_item = cursor_item, slot

    elif button == 2:
        if cursor_item is None and slot is not None:
            half = math.ceil(slot["count"] / 2)

            cursor_item = {
                "item": slot["item"],
                "count": half
            }

            slot["count"] -= half

            if slot["count"] <= 0:
                container_list[idx] = None

        elif cursor_item is not None:
            if slot is None:
                container_list[idx] = {
                    "item": cursor_item["item"],
                    "count": 1
                }

                cursor_item["count"] -= 1

                if cursor_item["count"] <= 0:
                    cursor_item = None

            elif (
                slot["item"] == cursor_item["item"]
                and slot["count"] < MAX_STACK
            ):
                slot["count"] += 1
                cursor_item["count"] -= 1

                if cursor_item["count"] <= 0:
                    cursor_item = None

    if is_crafting:
        update_crafting_recipe()

    refresh_inventory_ui()


# Crafting Grid Slots
craft_coords = [
    (98, 18),
    (116, 18),
    (98, 36),
    (116, 36)
]

craft_slot_els = []

for i, (bx, by) in enumerate(craft_coords):
    box = make_positioned_slot(bx, by)

    def bind_craft(idx):
        return create_proxy(
            lambda e: (
                e.preventDefault(),
                handle_slot_click(craft_grid, idx, e.button, True)
            )
        )

    box.addEventListener("mousedown", bind_craft(i))
    inv_panel.appendChild(box)
    craft_slot_els.append(box)


# Crafting Output Slot
output_slot_el = make_positioned_slot(154, 28)

output_slot_el.addEventListener(
    "mousedown",
    create_proxy(lambda e: (e.preventDefault(), craft_one()))
)

inv_panel.appendChild(output_slot_el)


# 36 Inventory Slots
inv_slot_els = [None] * 36

for i in range(36):
    if i < 9:
        bx = 8 + i * 18
        by = 142
    else:
        row = (i - 9) // 9
        col = (i - 9) % 9

        bx = 8 + col * 18
        by = 84 + row * 18

    box = make_positioned_slot(bx, by)

    def bind_inv(idx):
        return create_proxy(
            lambda e: (
                e.preventDefault(),
                handle_slot_click(inventory, idx, e.button, False)
            )
        )

    box.addEventListener("mousedown", bind_inv(i))
    inv_panel.appendChild(box)
    inv_slot_els[i] = box


def refresh_inventory_ui():
    active = inventory[selected_slot]
    player["selected_block"] = active["item"] if active else None

    for i in range(9):
        render_stack_into(hotbar_slots[i], inventory[i], size=46)
        render_stack_into(inv_slot_els[i], inventory[i], size=42)

    for i in range(9, 36):
        render_stack_into(inv_slot_els[i], inventory[i], size=42)

    for i in range(4):
        render_stack_into(craft_slot_els[i], craft_grid[i], size=42)

    render_stack_into(output_slot_el, craft_output, size=42)

    if cursor_item is not None and inventory_open:
        cursor_el.style.display = "block"
        render_stack_into(cursor_el, cursor_item, size=44)
    else:
        cursor_el.style.display = "none"


def toggle_inventory():
    global inventory_open, cursor_item

    inventory_open = not inventory_open

    if inventory_open:
        keys.clear()
        held_buttons.clear()

        inv_overlay.style.display = "flex"

        if document.pointerLockElement == renderer.domElement:
            document.exitPointerLock()

    else:
        if cursor_item is not None:
            give_item(cursor_item["item"], cursor_item["count"])
            cursor_item = None

        for i in range(4):
            if craft_grid[i] is not None:
                give_item(
                    craft_grid[i]["item"],
                    craft_grid[i]["count"]
                )
                craft_grid[i] = None

        update_crafting_recipe()

        inv_overlay.style.display = "none"
        renderer.domElement.requestPointerLock()

    refresh_inventory_ui()


def select_hotbar_slot(index):
    global selected_slot

    selected_slot = index
    selection_el.style.left = f"{index * 60 - 1}px"

    refresh_inventory_ui()


select_hotbar_slot(0)


def on_wheel(e):
    if inventory_open:
        return

    e.preventDefault()

    if e.deltaY > 0:
        select_hotbar_slot((selected_slot + 1) % 9)

    elif e.deltaY < 0:
        select_hotbar_slot((selected_slot - 1) % 9)


# ==========================================
# 8B. COORDINATES & PERFORMANCE
# ==========================================

coords_el = create_ui_element(
    "div",
    "",
    "position:fixed; top:60px; left:14px; "
    "color:white; background:rgba(0,0,0,0.55); "
    "padding:8px 12px; border-radius:6px; "
    "font-size:14px; font-family:monospace; "
    "z-index:10; pointer-events:none;"
)


fps_el = create_ui_element(
    "div",
    "FPS: -- | SPF: -- ms",
    "position:fixed; top:105px; left:14px; "
    "color:white; background:rgba(0,0,0,0.55); "
    "padding:8px 12px; border-radius:6px; "
    "font-size:14px; font-family:monospace; "
    "z-index:10; pointer-events:none;"
)


performance_recording = False
performance_samples = []
performance_start_iso = None
performance_start_perf = 0.0
download_cleanup_proxies = []


perf_record_btn = create_ui_element(
    "button",
    "Start recording",
    "position:fixed; top:150px; left:14px; "
    "color:white; background:rgba(0,0,0,0.72); "
    "border:1px solid rgba(255,255,255,0.35); "
    "padding:8px 12px; border-radius:6px; "
    "font-size:14px; font-family:monospace; "
    "z-index:25; cursor:pointer;"
)


def get_performance_position():
    feet_y = player["y"] - get_current_eye_height()

    return (
        f"{player['x']:.3f}",
        f"{feet_y:.3f}",
        f"{player['z']:.3f}"
    )


def record_performance_sample(event_name, fps_text="", spf_text=""):
    """Stores one timestamped performance sample for the CSV export."""

    if not performance_recording:
        return

    timestamp_utc = window.Date.new().toISOString()

    elapsed_seconds = (
        float(window.performance.now()) - performance_start_perf
    ) / 1000.0

    x, y, z = get_performance_position()

    performance_samples.append((
        event_name,
        timestamp_utc,
        f"{elapsed_seconds:.3f}",
        fps_text,
        spf_text,
        x,
        y,
        z
    ))


def download_performance_csv():
    """Downloads the current recording as a CSV spreadsheet."""

    lines = [
        "event,timestamp_utc,elapsed_seconds,fps,spf_ms,x,y,z"
    ]

    for sample in performance_samples:
        lines.append(",".join(str(value) for value in sample))

    csv_text = "\n".join(lines) + "\n"

    blob = window.Blob.new(
        to_js([csv_text]),
        js_obj({"type": "text/csv;charset=utf-8"})
    )

    download_url = window.URL.createObjectURL(blob)

    filename_stamp = (
        performance_start_iso
        .replace("-", "")
        .replace(":", "")
        .replace(".", "")
        .replace("T", "-")
        .replace("Z", "")
    )

    download_link = document.createElement("a")
    download_link.href = download_url
    download_link.download = (
        f"minecraft2-performance-{filename_stamp}.csv"
    )

    document.body.appendChild(download_link)
    download_link.click()
    download_link.remove()

    def cleanup_download_url():
        window.URL.revokeObjectURL(download_url)

        if cleanup_proxy in download_cleanup_proxies:
            download_cleanup_proxies.remove(cleanup_proxy)

    cleanup_proxy = create_proxy(cleanup_download_url)
    download_cleanup_proxies.append(cleanup_proxy)

    window.setTimeout(cleanup_proxy, 1000)


def toggle_performance_recording(event=None):
    global performance_recording
    global performance_samples, performance_start_iso
    global performance_start_perf

    if not performance_recording:
        performance_samples = []
        performance_recording = True

        performance_start_iso = window.Date.new().toISOString()
        performance_start_perf = float(window.performance.now())

        record_performance_sample("START")

        perf_record_btn.textContent = "Stop & Download CSV"
        perf_record_btn.style.background = "rgba(120,35,35,0.9)"

        return

    record_performance_sample(
        "STOP",
        f"{fps_value:.2f}",
        f"{spf_value:.2f}"
    )

    performance_recording = False

    perf_record_btn.textContent = "Start recording"
    perf_record_btn.style.background = "rgba(0,0,0,0.72)"

    download_performance_csv()


perf_record_btn.addEventListener(
    "click",
    create_proxy(toggle_performance_recording)
)

perf_record_btn.addEventListener(
    "mousedown",
    create_proxy(lambda e: e.stopPropagation())
)


# ==========================================
# 9. FULLSCREEN & INPUT
# ==========================================

def toggle_fullscreen(event=None):
    if not document.fullscreenElement:
        document.documentElement.requestFullscreen()

        if hasattr(window.navigator, "keyboard"):
            window.navigator.keyboard.lock(to_js(["Escape"]))

    else:
        if hasattr(window.navigator, "keyboard"):
            window.navigator.keyboard.unlock()

        document.exitFullscreen()


def on_fullscreen_change(event):
    is_fs = bool(document.fullscreenElement)

    hud_el.style.display = "none" if is_fs else "block"
    fs_btn.style.display = "none" if is_fs else "block"


def on_keydown(e):
    if e.code == "Escape" and inventory_open:
        e.preventDefault()
        toggle_inventory()
        return

    if e.code == "KeyE" and not e.repeat:
        toggle_inventory()
        return

    if inventory_open:
        return

    keys.add(e.code)

    if e.code.startswith("Digit"):
        number = int(e.code[5:])

        if 1 <= number <= 9:
            select_hotbar_slot(number - 1)

    elif e.code.startswith("Numpad"):
        number = int(e.code[6:])

        if 1 <= number <= 9:
            select_hotbar_slot(number - 1)

    if e.key.lower() == "f" and not e.repeat:
        toggle_fullscreen()


def on_keyup(e):
    keys.discard(e.code)


def on_mousemove(e):
    if inventory_open:
        cursor_el.style.left = f"{e.clientX}px"
        cursor_el.style.top = f"{e.clientY}px"
        return

    if document.pointerLockElement == renderer.domElement:
        player["yaw"] -= e.movementX * 0.0022

        player["pitch"] = max(
            -1.55,
            min(
                1.55,
                player["pitch"] - e.movementY * 0.0022
            )
        )


raycaster = THREE.Raycaster.new()
center = THREE.Vector2.new(0, 0)

wheel_proxy = create_proxy(on_wheel)

document.addEventListener(
    "wheel",
    wheel_proxy,
    js_obj({"passive": False})
)


# ==========================================
# 10. BLOCK TARGETING & ACTIONS
# ==========================================

def get_targeted_block():
    raycaster.setFromCamera(center, camera)

    hits = raycaster.intersectObjects(to_js(chunk_meshes))

    if hits.length == 0:
        return None

    hit = hits[0]

    if hit.distance > CONFIG["reach_distance"]:
        return None

    mesh_id = str(hit.object.uuid)
    positions = mesh_blocks.get(mesh_id)

    if positions is None:
        return None

    instance_id = int(hit.instanceId)

    if instance_id < 0 or instance_id >= len(positions):
        return None

    bx, by, bz = positions[instance_id]

    return hit, bx, by, bz


def perform_block_action(button):
    target = get_targeted_block()

    if target is None:
        return

    hit, bx, by, bz = target

    if button == 0:
        broken_type = world_blocks.get((bx, by, bz))

        remove_block(bx, by, bz)

        if broken_type is not None:
            give_item(broken_type, 1)

    elif button == 2:
        if player["selected_block"] is None:
            return

        nx = bx + round(hit.face.normal.x)
        ny = by + round(hit.face.normal.y)
        nz = bz + round(hit.face.normal.z)

        player_box = get_player_aabb(
            player["x"],
            player["y"],
            player["z"]
        )

        if not box_intersects_block(player_box, nx, ny, nz):
            add_block(
                nx,
                ny,
                nz,
                player["selected_block"]
            )

            consume_selected_item()


def on_mousedown(e):
    global block_action_timer

    if inventory_open:
        return

    if document.pointerLockElement != renderer.domElement:
        renderer.domElement.requestPointerLock()
        return

    if e.button not in (0, 2):
        return

    held_buttons.add(e.button)

    if block_action_timer <= 0:
        perform_block_action(e.button)
        block_action_timer = Block_Action_delay


def on_mouseup(e):
    held_buttons.discard(e.button)


def on_window_blur(e):
    held_buttons.clear()
    keys.clear()


def on_resize(e):
    camera.aspect = window.innerWidth / window.innerHeight
    camera.updateProjectionMatrix()
    renderer.setSize(window.innerWidth, window.innerHeight)


fs_btn.addEventListener(
    "click",
    create_proxy(toggle_fullscreen)
)

document.addEventListener(
    "fullscreenchange",
    create_proxy(on_fullscreen_change)
)

window.addEventListener("keydown", create_proxy(on_keydown))
window.addEventListener("keyup", create_proxy(on_keyup))
window.addEventListener("mousemove", create_proxy(on_mousemove))
window.addEventListener("mousedown", create_proxy(on_mousedown))
window.addEventListener("mouseup", create_proxy(on_mouseup))
window.addEventListener("blur", create_proxy(on_window_blur))

window.addEventListener(
    "contextmenu",
    create_proxy(lambda e: e.preventDefault())
)

window.addEventListener("resize", create_proxy(on_resize))


# ==========================================
# 11. PHYSICS
# ==========================================

def update_physics(dt):
    # Keep physics stable when the browser has a slow frame.
    dt = max(0.0, min(dt, 0.05))

    wants_crouch = (
        "ShiftLeft" in keys
        or "ShiftRight" in keys
    )

    set_crouching(wants_crouch)

    # Crouching slows grounded movement, not mid-air control.
    speed_multiplier = (
        CROUCH_SPEED_MULTIPLIER
        if player["crouching"] and player["grounded"]
        else 1.0
    )

    speed = CONFIG["walk_speed"] * 60 * dt * speed_multiplier

    forward_x = -math.sin(player["yaw"])
    forward_z = -math.cos(player["yaw"])
    right_x = math.cos(player["yaw"])
    right_z = -math.sin(player["yaw"])

    dx, dz = 0.0, 0.0

    if "KeyW" in keys:
        dx += forward_x
        dz += forward_z

    if "KeyS" in keys:
        dx -= forward_x
        dz -= forward_z

    if "KeyD" in keys:
        dx += right_x
        dz += right_z

    if "KeyA" in keys:
        dx -= right_x
        dz -= right_z

    length = math.hypot(dx, dz)

    if length > 0:
        dx = (dx / length) * speed
        dz = (dz / length) * speed

    # Confirm floor contact before movement.
    support_y = get_floor_support_y(
        player["x"],
        player["y"],
        player["z"]
    )

    if player["grounded"] and player["vy"] <= 0:
        if support_y is None:
            player["grounded"] = False
        else:
            player["y"] = (
                support_y + 0.5 + get_current_eye_height()
            )
            player["vy"] = 0.0

    def can_move_to(candidate_x, candidate_z):
        """Checks collision and crouch support before accepting movement."""

        if collides_with_world(
            candidate_x,
            player["y"],
            candidate_z
        ):
            return False

        if not (player["crouching"] and player["grounded"]):
            return True

        current_support = get_ground_support_fraction(
            player["x"],
            player["y"],
            player["z"]
        )

        candidate_support = get_ground_support_fraction(
            candidate_x,
            player["y"],
            candidate_z
        )

        # Recover gracefully if support is already nearly zero.
        if current_support <= 0.000001:
            return True

        # Normally, never move past the minimum support threshold.
        if current_support >= CROUCH_MIN_SUPPORT_FRACTION:
            return (
                candidate_support
                >= CROUCH_MIN_SUPPORT_FRACTION - 0.000001
            )

        # If already below the threshold, don't lose any more support.
        return candidate_support >= current_support - 0.000001

    # Move in small diagonal steps first.
    # If blocked, try each axis separately to allow wall/corner sliding.
    move_distance = max(abs(dx), abs(dz))

    if move_distance > 0:
        steps = max(1, math.ceil(move_distance / 0.05))

        step_x = dx / steps
        step_z = dz / steps

        for _ in range(steps):
            candidate_x = player["x"] + step_x
            candidate_z = player["z"] + step_z

            # Try moving on both axes together.
            if can_move_to(candidate_x, candidate_z):
                player["x"] = candidate_x
                player["z"] = candidate_z
                continue

            moved = False

            # If diagonal movement is blocked, try X.
            if abs(step_x) > 0.0000001:
                candidate_x = player["x"] + step_x

                if can_move_to(candidate_x, player["z"]):
                    player["x"] = candidate_x
                    moved = True

            # Then try Z, using the possibly updated X position.
            if abs(step_z) > 0.0000001:
                candidate_z = player["z"] + step_z

                if can_move_to(player["x"], candidate_z):
                    player["z"] = candidate_z
                    moved = True

            if not moved:
                break

    # Re-check floor contact after movement.
    if player["grounded"] and player["vy"] <= 0:
        support_y = get_floor_support_y(
            player["x"],
            player["y"],
            player["z"]
        )

        if support_y is None:
            player["grounded"] = False
        else:
            player["y"] = (
                support_y + 0.5 + get_current_eye_height()
            )
            player["vy"] = 0.0

    # Jump only from a confirmed grounded state.
    if "Space" in keys and player["grounded"]:
        player["vy"] = CONFIG["jump_force"] * 60
        player["grounded"] = False

    # Apply gravity only while airborne.
    if not player["grounded"]:
        gravity = CONFIG["gravity"] * 3600

        current_vy = player["vy"]
        dy = current_vy * dt - 0.5 * gravity * dt * dt
        next_vy = current_vy - gravity * dt

        vertical_steps = max(1, math.ceil(abs(dy) / 0.20))
        vertical_step = dy / vertical_steps

        blocked = False

        for _ in range(vertical_steps):
            candidate_y = player["y"] + vertical_step

            if collides_with_world(
                player["x"],
                candidate_y,
                player["z"]
            ):
                blocked = True

                if vertical_step < 0:
                    feet_next = (
                        player["y"]
                        - get_current_eye_height()
                        + vertical_step
                    )

                    ground_block_y = math.floor(
                        feet_next + 0.5 - 0.000001
                    )

                    player["y"] = (
                        ground_block_y
                        + 0.5
                        + get_current_eye_height()
                    )

                    player["vy"] = 0.0
                    player["grounded"] = True

                else:
                    # Hit a ceiling: stop upward momentum.
                    player["vy"] = 0.0

                break

            player["y"] = candidate_y

        if not blocked:
            player["vy"] = next_vy
            player["grounded"] = False

    # Respawn.
    if player["y"] < -15:
        player["crouching"] = False

        player["x"], player["y"], player["z"] = find_safe_spawn(
            0.0,
            5.0,
            0.0
        )

        player["vy"] = 0.0
        player["grounded"] = True


# ==========================================
# 11A. DAY/NIGHT CYCLE
# ==========================================

NIGHT_SKY = THREE.Color.new(0x070B19)
SUNSET_SKY = THREE.Color.new(0xD96B43)
DAY_SKY = THREE.Color.new(CONFIG["sky_color"])


def update_day_night(dt):
    global day_time

    day_time = (day_time + dt / CONFIG["day_length"]) % 1.0

    angle = day_time * math.tau
    sun_height = math.sin(angle)

    sun.position.set(
        math.cos(angle) * 50,
        sun_height * 50,
        15
    )

    daylight = max(
        0.0,
        min(1.0, (sun_height + 0.25) / 0.5)
    )

    daylight = daylight * daylight * (3.0 - 2.0 * daylight)

    sun_factor = max(0.0, min(1.0, sun_height / 0.2))

    ambient.intensity = (
        CONFIG["night_ambient"]
        + (CONFIG["day_ambient"] - CONFIG["night_ambient"]) * daylight
    )

    sun.intensity = (
        CONFIG["night_sun"]
        + (CONFIG["day_sun"] - CONFIG["night_sun"]) * sun_factor
    )

    horizon_glow = max(0.0, 1.0 - abs(sun_height) * 4.0)

    sky_color = NIGHT_SKY.clone().lerp(DAY_SKY, daylight)

    if horizon_glow > 0:
        sky_color.lerp(SUNSET_SKY, horizon_glow * 0.45)

    scene.background = sky_color
    scene.fog.color = sky_color


# ==========================================
# 12. GAME LOOP
# ==========================================

previous_timestamp = None

fps_last_timestamp = None
fps_frame_count = 0
fps_value = 0.0
spf_value = 0.0


def animate(timestamp):
    global previous_timestamp, block_action_timer
    global fps_last_timestamp, fps_frame_count
    global fps_value, spf_value

    if previous_timestamp is None:
        dt = 1 / 60
    else:
        dt = (timestamp - previous_timestamp) / 1000

    previous_timestamp = timestamp

    # Measure frame performance.
    fps_frame_count += 1

    if fps_last_timestamp is None:
        fps_last_timestamp = timestamp

    fps_elapsed = timestamp - fps_last_timestamp

    if fps_elapsed >= 1000:
        fps_value = fps_frame_count * 1000 / fps_elapsed
        spf_value = fps_elapsed / fps_frame_count

        fps_el.textContent = (
            f"FPS: {fps_value:.1f} | "
            f"SPF: {spf_value:.2f} ms"
        )

        if performance_recording:
            record_performance_sample(
                "SAMPLE",
                f"{fps_value:.2f}",
                f"{spf_value:.2f}"
            )

        fps_frame_count = 0
        fps_last_timestamp = timestamp

    dt = min(dt, 0.05)

    update_day_night(dt)
    update_physics(dt)

    # Update coordinates.
    feet_y = player["y"] - get_current_eye_height()

    coords_el.textContent = (
        f"XYZ: {math.floor(player['x'])}, "
        f"{math.floor(feet_y)}, "
        f"{math.floor(player['z'])}"
    )

    # Repeat held actions.
    if held_buttons:
        block_action_timer -= dt

        if block_action_timer <= 0:
            button = 0 if 0 in held_buttons else 2
            perform_block_action(button)
            block_action_timer = Block_Action_delay

    else:
        block_action_timer = 0.0

    camera.position.set(
        player["x"],
        player["y"],
        player["z"]
    )

    camera.rotation.y = player["yaw"]
    camera.rotation.x = player["pitch"]

    target = get_targeted_block()

    if target is not None:
        hit, bx, by, bz = target

        outline.position.set(bx, by, bz)
        outline.visible = True

    else:
        outline.visible = False

    renderer.render(scene, camera)
    window.requestAnimationFrame(animate_proxy)


animate_proxy = create_proxy(animate)
window.requestAnimationFrame(animate_proxy)
