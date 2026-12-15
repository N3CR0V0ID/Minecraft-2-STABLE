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


# ==========================================
# 1. GAME STATE
# ==========================================

player = {
    "x": 0.0, "y": 4.0, "z": 0.0,
    "vy": 0.0, "yaw": 0.0, "pitch": 0.0,
    "grounded": False,
    "selected_block": "grass",
}

keys = set()
held_buttons = set()
block_action_timer = 0.0

world_blocks = {}
chunk_meshes = []
mesh_blocks = {}

# Highest block in each X/Z column.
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

# Day/night cycle state.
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


# ==========================================
# 4. BLOCK GEOMETRY (Minecraft Face Shading) & MATERIALS
# ==========================================

def create_shaded_box():
    """Creates a 1x1x1 box with Minecraft's directional face brightness."""
    geo = THREE.BoxGeometry.new(1, 1, 1)
    # Three.js BoxGeometry face order: [+X (East), -X (West), +Y (Top), -Y (Bottom), +Z (South), -Z (North)]
    face_shades = [0.6, 0.6, 1.0, 0.5, 0.8, 0.8]
    colors = []
    for shade in face_shades:
        # 4 vertices per face in BoxGeometry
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

    chunk_blocks = {}

    for position, block_type in world_blocks.items():
        x, y, z = position

        block_cx, block_cz = chunk_coords(
            x,
            z,
            CONFIG["chunk_size"]
        )

        if block_cx == cx and block_cz == cz:
            chunk_blocks[position] = block_type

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

    # Update the column height.
    column_key = (position[0], position[2])

    current_top = column_tops.get(column_key)

    if current_top is None or position[1] > current_top:
        column_tops[column_key] = position[1]

    cx, cz = chunk_coords(
        position[0],
        position[2],
        CONFIG["chunk_size"]
    )

    rebuild_chunk(cx, cz)


def remove_block(x, y, z):
    position = (int(x), int(y), int(z))

    if position not in world_blocks:
        return

    del world_blocks[position]

    # Update the column height if the top block was removed.
    column_key = (position[0], position[2])

    if column_tops.get(column_key) == position[1]:
        new_top = None

        # Search downwards for the next remaining block.
        for check_y in range(position[1] - 1, -129, -1):
            if (position[0], check_y, position[2]) in world_blocks:
                new_top = check_y
                break

        if new_top is None:
            column_tops.pop(column_key, None)
        else:
            column_tops[column_key] = new_top

    cx, cz = chunk_coords(
        position[0],
        position[2],
        CONFIG["chunk_size"]
    )

    rebuild_chunk(cx, cz)


# Generate terrain.
block_radius = (
    CONFIG["world_chunk_radius"]
    * CONFIG["chunk_size"]
)

for x, y, z, block_type in generate_world_blocks(
    block_radius
):
    world_blocks[(x, y, z)] = block_type


# Build the height map once after terrain generation.
for (x, y, z) in world_blocks:
    key = (x, z)

    if key not in column_tops or y > column_tops[key]:
        column_tops[key] = y


# Build initial chunks.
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

def get_player_aabb(px, py, pz):
    feet_y = py - EYE_HEIGHT

    return (
        px - PLAYER_HALF_W,
        px + PLAYER_HALF_W,
        feet_y,
        feet_y + PLAYER_HEIGHT,
        pz - PLAYER_HALF_W,
        pz + PLAYER_HALF_W,
    )


def box_intersects_block(aabb, bx, by, bz):
    min_x, max_x, min_y, max_y, min_z, max_z = aabb

    return (
        max_x > bx - 0.5 and min_x < bx + 0.5
        and max_y > by - 0.5 and min_y < by + 0.5
        and max_z > bz - 0.5 and min_z < bz + 0.5
    )


def collides_with_world(px, py, pz):
    aabb = get_player_aabb(px, py, pz)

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

        # Reject positions outside the radius.
        if dx * dx + dz * dz > 100:
            continue

        # Never check the same column twice.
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

    # No columns contained blocks: use exact world spawn.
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
    "Click screen to play • WASD Move • Space Jump • "
    "Hold Left-Click Break • Hold Right-Click Place • F Full Screen",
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
# 8A. HOTBAR
# ==========================================

hotbar_blocks = [
    "grass",
    "dirt",
    "stone",
    "cobblestone",
    None,
    None,
    None,
    None,
    None
]

hotbar_icons = {
    "grass": "textures/grass_top.png",
    "dirt": "textures/dirt.png",
    "stone": "textures/stone.png",
    "cobblestone": "textures/cobblestone.png"
}

selected_slot = 0

hotbar_el = create_ui_element(
    "div",
    "",
    "position:fixed; bottom:12px; left:50%; "
    "transform:translateX(-50%); "
    "width:546px; height:66px; "
    "background:url('textures/hotbar.png') "
    "center/100% 100% no-repeat; "
    "z-index:20; pointer-events:none;"
)

hotbar_slots = []

for i, block in enumerate(hotbar_blocks):
    slot = document.createElement("div")

    slot.style.cssText = (
        f"position:absolute; left:{i * 60 + 3}px; "
        "top:3px; width:60px; height:60px; "
        "display:flex; align-items:center; "
        "justify-content:center;"
    )

    if block is not None:
        icon = document.createElement("img")
        icon.src = hotbar_icons[block]
        icon.style.cssText = (
            "width:48px; height:48px; "
            "image-rendering:pixelated;"
        )
        slot.appendChild(icon)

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


def select_hotbar_slot(index):
    global selected_slot

    selected_slot = index
    player["selected_block"] = hotbar_blocks[index]

    selection_el.style.left = f"{index * 60 - 1}px"


select_hotbar_slot(0)


def on_wheel(e):
    e.preventDefault()

    if e.deltaY > 0:
        select_hotbar_slot((selected_slot + 1) % 9)
    elif e.deltaY < 0:
        select_hotbar_slot((selected_slot - 1) % 9)


# ==========================================
# 8B. COORDINATES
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


# ==========================================
# 9. FULLSCREEN & INPUT
# ==========================================

def toggle_fullscreen(event=None):
    if not document.fullscreenElement:
        document.documentElement.requestFullscreen()
    else:
        document.exitFullscreen()


def on_fullscreen_change(event):
    is_fs = bool(document.fullscreenElement)

    hud_el.style.display = "none" if is_fs else "block"
    fs_btn.style.display = "none" if is_fs else "block"


def on_keydown(e):
    keys.add(e.code)

    # Hotbar selection.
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
        remove_block(bx, by, bz)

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

        if not box_intersects_block(
            player_box, nx, ny, nz
        ):
            add_block(
                nx,
                ny,
                nz,
                player["selected_block"]
            )


def on_mousedown(e):
    global block_action_timer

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
    speed = CONFIG["walk_speed"] * 60 * dt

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

    # Horizontal collision.
    if not collides_with_world(
        player["x"] + dx,
        player["y"],
        player["z"]
    ):
        player["x"] += dx

    if not collides_with_world(
        player["x"],
        player["y"],
        player["z"] + dz
    ):
        player["z"] += dz

    # Jump.
    if "Space" in keys and player["grounded"]:
        player["vy"] = CONFIG["jump_force"] * 60
        player["grounded"] = False

    gravity = CONFIG["gravity"] * 3600

    dy = (
        player["vy"] * dt
        - 0.5 * gravity * dt * dt
    )

    next_y = player["y"] + dy

    # Vertical collision.
    if not collides_with_world(
        player["x"],
        next_y,
        player["z"]
    ):
        player["y"] = next_y
        player["vy"] -= gravity * dt
        player["grounded"] = False

    else:
        if player["vy"] < 0:
            feet_y = player["y"] - EYE_HEIGHT

            ground_block_y = math.floor(
                feet_y + dy + 0.5
            )

            player["y"] = (
                ground_block_y + 0.5 + EYE_HEIGHT
            )

            player["grounded"] = True

        player["vy"] = 0.0

    # Respawn.
    if player["y"] < -15:
        player["x"], player["y"], player["z"] = find_safe_spawn(
            0.0, 5.0, 0.0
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

    # Smooth solar arc: +1.0 at noon (0.25), 0.0 at horizon (0.0 & 0.5), -1.0 at midnight (0.75)
    angle = day_time * math.tau
    sun_height = math.sin(angle)

    # Orbit the sun smoothly around the world
    sun.position.set(
        math.cos(angle) * 50,
        sun_height * 50,
        15
    )

    # Smooth twilight fade between sun_height -0.25 (deep night) and +0.25 (full day)
    daylight = max(0.0, min(1.0, (sun_height + 0.25) / 0.5))
    # Smoothstep curve eliminates harsh linear snapping
    daylight = daylight * daylight * (3.0 - 2.0 * daylight)

    # Sun light turns completely off below the horizon so sides darken at night
    sun_factor = max(0.0, min(1.0, sun_height / 0.2))

    ambient.intensity = (
        CONFIG["night_ambient"]
        + (CONFIG["day_ambient"] - CONFIG["night_ambient"]) * daylight
    )
    sun.intensity = (
        CONFIG["night_sun"]
        + (CONFIG["day_sun"] - CONFIG["night_sun"]) * sun_factor
    )

    # Sky color transitions: Night -> Sunset orange -> Day blue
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


def animate(timestamp):
    global previous_timestamp, block_action_timer

    if previous_timestamp is None:
        dt = 1 / 60
    else:
        dt = (timestamp - previous_timestamp) / 1000

    previous_timestamp = timestamp
    dt = min(dt, 0.05)

    update_day_night(dt)
    update_physics(dt)

    # Update coordinates.
    feet_y = player["y"] - EYE_HEIGHT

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
