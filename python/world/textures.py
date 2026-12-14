
from pyscript import window

THREE = window.THREE

texture_loader = THREE.TextureLoader.new()


def load_pixel_texture(file_path):
    tex = texture_loader.load(file_path)
    tex.magFilter = THREE.NearestFilter
    tex.minFilter = THREE.NearestFilter
    return tex


def load_textures():
    return {
        "grass_top": load_pixel_texture("textures/grass_top.png"),
        "grass_side": load_pixel_texture("textures/grass_side.png"),
        "dirt": load_pixel_texture("textures/dirt.png"),
        "stone": load_pixel_texture("textures/stone.png"),
        "cobblestone": load_pixel_texture("textures/cobblestone.png"),
    }
