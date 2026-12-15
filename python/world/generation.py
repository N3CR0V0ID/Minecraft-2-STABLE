import math
from core.config import CONFIG


def smooth(t):
    """Smooth interpolation between grid points."""
    return t * t * (3 - 2 * t)


def lerp(a, b, t):
    return a + (b - a) * t


def random_value(x, z, seed):
    """Deterministic pseudo-random value between 0 and 1."""
    n = x * 374761393 + z * 668265263 + seed * 1442695041
    n = (n ^ (n >> 13)) * 1274126177
    n = n ^ (n >> 16)

    return (n & 0xFFFFFFFF) / 0xFFFFFFFF


def value_noise(x, z, scale, seed):
    """Generate smooth 2D value noise."""
    x /= scale
    z /= scale

    x0 = math.floor(x)
    z0 = math.floor(z)

    tx = smooth(x - x0)
    tz = smooth(z - z0)

    a = random_value(x0, z0, seed)
    b = random_value(x0 + 1, z0, seed)
    c = random_value(x0, z0 + 1, seed)
    d = random_value(x0 + 1, z0 + 1, seed)

    top = lerp(a, b, tx)
    bottom = lerp(c, d, tx)

    return lerp(top, bottom, tz)


def terrain_height(x, z, seed):
    """Calculate terrain height at a world position."""
    broad = value_noise(x, z, 18, seed)
    detail = value_noise(x, z, 7, seed + 1)

    height = -1 + broad * 5 + detail * 1.5

    return round(height)


def generate_world_blocks(radius, seed=None):
    """Generate the initial world as a list of block positions."""
    if seed is None:
        seed = CONFIG.get("seed", 42)

    blocks = []

    for x in range(-radius, radius):
        for z in range(-radius, radius):
            height = terrain_height(x, z, seed)

            for y in range(-3, height + 1):
                if y == height:
                    block_type = "grass"
                elif y >= height - 2:
                    block_type = "dirt"
                else:
                    block_type = "stone"

                blocks.append((x, y, z, block_type))

    return blocks
