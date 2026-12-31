"""Original sectional surfaces for Studio's joint-driven seating mannequin.

Local dimensions are millimetres at the reference height. Each part's long
axis is +Y. In the torso frame +X is the occupant's right and -Z is forward.
The templates contain no sampled game geometry or animation.
"""
from functools import lru_cache

import numpy as np


# Diffuse panel colours. The viewport controls lighting and transparency.
SHELL = (.83, .85, .85)
CHIN = (.75, .78, .79)
PLATE = (.65, .71, .74)
METAL = (.42, .49, .54)
SEAM = (.24, .30, .34)
BOOT = (.15, .20, .24)
INK = (.085, .115, .14)
SIGNAL = (.23, .79, .71)
MARK = (.98, .78, .32)


@lru_cache(maxsize=24)
def _topology(n, rows):
    """Connect successive circumferences and close the two end caps."""
    a = np.arange(n*(rows-1), dtype=np.int32)
    b = a + 1 - n*((a+1) % n == 0)
    first = np.arange(n)
    second = (first+1) % n
    top = (rows-1)*n
    return np.vstack((np.stack((a, a+n, b+n), axis=1), np.stack((a, b+n, b), axis=1),
                      np.stack((np.full(n, top+n), first, second), axis=1),
                      np.stack((np.full(n, top+n+1), second+top, first+top), axis=1)))


@lru_cache(maxsize=24)
def _profile(n, power):
    angle = np.arange(n)*(2*np.pi/n)
    circle = np.stack((np.sin(angle), np.zeros_like(angle), -np.cos(angle)), axis=-1)
    return np.sign(circle)*np.abs(circle)**power


class _Shell:
    """Loft closed circumferences, with optional sculpting or curved axes."""
    def __init__(self):
        self.items = []

    def loft(self, sections, color, *, n=16, power=1., offset=None, axis=None, sculpt=None):
        # Each station carries distance along the bone, half-width, half-depth,
        # and optionally a depth offset and lateral offset from the bone.
        section = np.zeros((len(sections), 5))
        for i, row in enumerate(sections):
            section[i, :len(row)] = row
        vertices = (_profile(n, power)[None, :, :]*section[:, None, [1, 0, 2]]
                    + section[:, None, [4, 0, 3]])
        colors = np.broadcast_to(np.asarray(color) if np.ndim(color) == 1
                                 else np.asarray(color)[:, None, :], vertices.shape).copy()
        if sculpt:
            sculpt(vertices, colors)
        if axis is not None:
            vertices = vertices @ axis.T
        if offset is not None:
            vertices += offset
        self._surface(vertices, colors)

    def bend(self, path, color):
        # Sweep a soft cross-section along each phalanx. Bending along the
        # path keeps the inside radius of a grasp clear of the steering rim.
        path = np.asarray(path)
        center = path[:, :3]
        tangent = np.gradient(center, axis=0)
        tangent /= np.linalg.norm(tangent, axis=1)[:, None]
        depth = np.cross([1., 0., 0.], tangent)
        depth /= np.linalg.norm(depth, axis=1)[:, None]
        width = np.cross(tangent, depth)
        circ = _profile(8, .91)
        vertices = center[:, None, :] + path[:, 3:, None]*(
            width[:, None, :]*circ[None, :, :1] + depth[:, None, :]*circ[None, :, 2:])
        colors = np.broadcast_to(np.asarray(color)[:, None, :], vertices.shape)
        self._surface(vertices, colors)

    def _surface(self, vertices, colors):
        rows, n = vertices.shape[:2]
        points = np.vstack((vertices.reshape(-1, 3), vertices[[0, -1]].mean(axis=1)))
        tint = np.vstack((colors.reshape(-1, 3), colors[[0, -1]].mean(axis=1)))
        self.items.append((points, tint, _topology(n, rows)))

    def finish(self):
        points, tint, triangles = zip(*self.items)
        offsets = np.cumsum([0]+[len(p) for p in points[:-1]])
        xyz = np.vstack(points)*.001
        rgb = np.vstack(tint)
        indices = np.vstack([triangle+i for triangle, i in zip(triangles, offsets)])
        abc = xyz[indices]
        face = np.cross(abc[:, 1]-abc[:, 0], abc[:, 2]-abc[:, 0])
        face /= np.linalg.norm(face, axis=1)[:, None]
        normal = np.zeros_like(xyz)
        for corner in indices.T:
            np.add.at(normal, corner, face)
        normal /= np.linalg.norm(normal, axis=1)[:, None]
        return xyz, normal, rgb.astype(np.float32), indices.astype(np.uint32)


def _pivot(shell, offset, side, radius, *, mark=False):
    """Concentric bearing and cover on the outside of an articulated panel."""
    matrix = np.array(((0, side, 0), (-side, 0, 0), (0, 0, 1)))
    profile = np.array(((-.28, .82, .82), (-.16, 1, 1), (.01, .99, .99),
                        (.08, .89, .89), (.11, .77, .77), (.12, .68, .68),
                        (.14, .62, .62), (.19, .54, .54)))*radius
    shell.loft(profile, [INK, BOOT, SEAM, METAL, PLATE, PLATE, INK, MARK if mark else BOOT],
               n=14, axis=matrix, offset=offset)


def _head(shell):
    def features(p, color):
        # Orbital depressions, cheekbone, nasal bridge and a softly squared
        # chin. Details are continuous with the skull rather than overlays.
        x, y, z = np.moveaxis(p, -1, 0)
        front = np.clip((-z-32)/34, 0., 1.)
        eye = np.exp(-((abs(x)-32)/19)**2 - ((y-12)/12)**2)
        cheek = np.exp(-((abs(x)-43)/21)**2 - ((y+16)/20)**2)
        bridge = np.exp(-(x/12)**2 - ((y+5)/29)**2)
        nose = np.exp(-(x/14)**2 - ((y+23)/10)**2)
        jaw = np.exp(-((y+77)/31)**2)
        z += front*(3*eye - 7*cheek - 10*bridge - 12*nose - 4*jaw)
        x *= 1.-.135*jaw*front
        mask = (z < -43) & (y >= 0) & (y <= 24) & (abs(x) > 8)
        color[mask] = SEAM
        color[(eye > .27) & (z < -43)] = INK
        color[(abs(x) < 22) & (y == -55) & (z < -39)] = METAL

    shell.loft([(-104, 22, 18, -46), (-99, 38, 41, -33), (-88, 52, 62, -17),
                (-73, 62, 70, -9), (-60, 67, 77, -5), (-55, 69, 78, -2),
                (-51, 70, 81, -2), (-37, 73, 85, 0), (-31, 74, 88, 1),
                (-24, 76, 90, 2), (-13, 78, 93, 4), (-3, 79, 94, 4),
                (0, 79, 94, 4), (7, 80, 95, 4), (12, 80, 96, 4), (19, 80, 96, 4),
                (24, 80, 97, 4), (27, 80, 98, 4), (38, 80, 99, 5),
                (54, 78, 94, 6), (64, 75, 91, 6), (72, 72, 87, 7), (87, 62, 75, 7),
                (94, 55, 66, 8), (100, 48, 57, 8), (106, 39, 45, 9), (110, 30, 34, 9),
                (113, 21, 24, 9), (115, 10, 11, 9)],
               SHELL, n=40, power=.93, sculpt=features)
    for sign in (-1, 1):
        # Eye references and orientation markers at the temples.
        shell.loft([(-5, 6, 4), (-3, 10, 7), (0, 11, 8), (3, 10, 7), (5, 6, 4)],
                   [SEAM, INK, SIGNAL, INK, SEAM], n=12, offset=(sign*31.5, 12, -83))
        _pivot(shell, (sign*82, -2, 1), sign, 21, mark=True)


def _neck(shell):
    shell.loft([(-43, 51, 39, 1), (5, 60, 54, 5), (11, 60, 54, 5), (14, 53, 47, 5),
                (27, 50, 48, 7), (31, 47, 45, 7), (38, 47, 46, 9), (43, 50, 49, 9),
                (58, 51, 50, 11), (63, 48, 47, 10), (77, 54, 54, 9), (106, 56, 49, 6)],
               [INK, BOOT, SEAM, INK, SEAM, INK, BOOT, METAL, SEAM, INK, BOOT, INK])


def _chest(shell):
    def breastplate(p, _):
        x, y, z = np.moveaxis(p, -1, 0)
        curvature = np.exp(-((abs(x)-76)/59)**2 - ((y-183)/69)**2)
        z -= np.clip((-z-45)/28, 0., 1.) * 10 * curvature
        # Shoulder clearance below the arm socket.
        x *= 1.-.073*np.exp(-((y-189)/38)**2)*(abs(x)/180.)**2

    shell.loft([(-8, 118, 85, -3), (1, 131, 92, -4), (9, 138, 98, -6),
                (15, 139, 99, -6), (23, 140, 101, -6), (59, 150, 106, -7),
                (117, 161, 112, -10), (151, 170, 114, -9), (183, 175, 114, -8),
                (212, 178, 107, -5), (243, 181, 97, -2), (266, 179, 84, 0),
                (283, 163, 72, 0), (296, 121, 61, 0), (309, 76, 53, 1),
                (315, 67, 51, 2)],
               [BOOT, SEAM, PLATE, PLATE, SHELL, SHELL, SHELL, SHELL, SHELL, SHELL,
                SHELL, SHELL, SHELL, PLATE, METAL, SEAM], n=24, power=.84, sculpt=breastplate)
    # Centre reference disk. The inner quarters help judge torso pitch.
    axis = np.array(((1, 0, 0), (0, 0, 1), (0, -1, 0)))
    shell.loft([(-6, 34, 34), (2, 34, 34), (4, 30, 30), (5, 27, 27)],
               [SEAM, METAL, BOOT, INK], n=24, axis=axis, offset=(0, 156, -126))
    for sign in (-1, 1):
        phi = np.linspace(.035, np.pi*.5-.035, 8)
        x, z = np.cos(phi)*sign, np.sin(phi)*sign
        outline = np.column_stack((np.r_[x, x[::-1]*.08], np.r_[z, z[::-1]*.08]))
        p = np.zeros((2, len(outline), 3))
        p[:, :, [0, 2]] = outline*24
        p[1, :, 1] = 2.
        shell._surface(p @ axis.T + (0, 156, -130), np.broadcast_to(MARK, p.shape))


def _abdomen(shell):
    shell.loft([(16, 116, 87), (65, 145, 94), (84, 147, 91), (91, 135, 85),
                (102, 130, 88), (115, 130, 90), (119, 124, 84), (128, 124, 85),
                (133, 129, 90), (149, 129, 92), (154, 125, 86), (163, 125, 85),
                (168, 130, 90), (183, 130, 90), (190, 126, 87), (208, 124, 85)],
               [INK, BOOT, BOOT, INK, SEAM, SEAM, INK, INK, METAL, SEAM, INK, BOOT,
                SEAM, SEAM, INK, BOOT], n=20, power=.85)


def _hips(shell):
    shell.loft([(-86, 85, 77, 18), (-79, 139, 102, 16), (-56, 169, 111, 14),
                (-25, 173, 120, 10), (12, 176, 114, 7), (39, 171, 106, 3),
                (62, 163, 101, 2), (76, 158, 99, 0), (82, 156, 97, 0),
                (87, 151, 93, 0), (94, 143, 88, 0)],
               [SEAM, BOOT, SEAM, PLATE, PLATE, PLATE, CHIN, CHIN, SIGNAL, SEAM, BOOT],
               n=20, power=.8)

def _upper_arm(shell, side):
    shell.loft([(-56, 22, 23), (-48, 44, 44), (-27, 62, 60), (3, 66, 64),
                (26, 63, 63), (37, 58, 60), (43, 56, 57), (48, 54, 53)],
               [METAL, PLATE, CHIN, SHELL, SHELL, PLATE, METAL, INK])
    shell.loft([(17, 47, 46), (50, 54, 54), (59, 57, 57), (86, 56, 56, -3),
                (132, 51, 57, -1), (165, 49, 56, 2), (198, 45, 50, 4),
                (228, 40, 43, 1), (237, 40, 42), (245, 40, 42), (263, 37, 37)],
               [BOOT, SEAM, PLATE, SHELL, SHELL, SHELL, SHELL, CHIN, METAL, SEAM, BOOT],
               n=14, power=.93)
    _pivot(shell, (65*side, 2, 0), side, 22)


def _forearm(shell, side):
    shell.loft([(-36, 24, 21), (-24, 38, 36), (-10, 43, 42),
                (11, 42, 42), (30, 34, 33), (40, 22, 23)],
               [INK, BOOT, SEAM, BOOT, INK, BOOT], n=14)
    _pivot(shell, (43*side, 3, 0), side, 26, mark=True)
    shell.loft([(19, 29, 30), (32, 38, 40, -2), (41, 41, 43, -4),
                (65, 45, 47, -6), (86, 45, 48, -5), (118, 42, 45, -1),
                (159, 36, 38), (199, 31, 31), (220, 30, 27), (225, 30, 27),
                (230, 29, 26), (237, 25, 22)],
               [BOOT, METAL, PLATE, SHELL, SHELL, SHELL, SHELL, CHIN, CHIN, SIGNAL, METAL, SEAM],
               n=14, power=.89)


def _wrist(shell):
    shell.loft([(-32, 22, 21), (-15, 30, 25), (-6, 30, 26), (3, 28, 24),
                (13, 26, 22), (25, 23, 19)],
               [INK, BOOT, SEAM, SEAM, BOOT, INK], n=12)


def _palm(shell, side, grip):
    _wrist(shell)
    if grip:
        d = -side
        shell.loft([(-4, 23, 18), (10, 28, 20, 1*d), (29, 39, 20, 7*d),
                    (47, 43, 18, 18*d), (62, 43, 13, 25*d), (73, 38, 10, 27*d)],
                   [SEAM, PLATE, SHELL, SHELL, CHIN, PLATE], power=.78, n=12)
        for i, x in enumerate((30., 10., -10., -29.)):
            start = (0, 0, 2, 5)[i]
            end = (0, -4, 1, 10)[i]
            shell.bend([(x, 57-start, 25*d, 8), (x, 75-start, 28*d, 10),
                        (x, 88, 26*d, 10), (x, 100, 20*d, 8.6), (x, 104, 10*d, 8),
                        (x, 105, -5*d, 9), (x, 99, -17*d, 7.7),
                        (x, 85+end*.5, -28*d, 8), (x, 73+end, -29*d, 5)],
                       [CHIN, CHIN, SHELL, PLATE, CHIN, SHELL, METAL, PLATE, SEAM])
        shell.bend([(15, 18, 0, 11), (29, 35, -10*d, 15), (39, 47, -20*d, 13),
                    (39, 62, -30*d, 10), (32, 76, -36*d, 10), (25, 86, -37*d, 6)],
                   [PLATE, SHELL, SHELL, METAL, CHIN, PLATE])
    else:
        shell.loft([(-3, 22, 17), (11, 27, 18, 1), (39, 38, 21), (65, 43, 19, -1),
                    (81, 43, 15, -3), (92, 40, 11, -5)],
                   [SEAM, PLATE, SHELL, SHELL, CHIN, PLATE], power=.8, n=12)
        for i, x in enumerate((-30., -10., 10., 29.)):
            length = (80., 93., 87., 69.)[i]
            x *= side
            shell.bend([(x, 76, -5, 9), (x, 92, -6, 10), (x*1.04, 88+.34*length, -8, 9),
                        (x*1.06, 88+.44*length, -10, 8), (x*1.07, 88+.62*length, -14, 8),
                        (x*1.08, 88+.73*length, -18, 7), (x*1.09, 88+.94*length, -25, 7),
                        (x*1.09, 88+length, -29, 4)],
                       [METAL, CHIN, SHELL, PLATE, SHELL, METAL, CHIN, PLATE])
        x = -side
        shell.bend([(19*x, 20, -4, 12), (31*x, 40, -13, 14), (44*x, 55, -17, 12),
                    (54*x, 72, -20, 10), (62*x, 87, -23, 10), (64*x, 99, -25, 6)],
                   [PLATE, SHELL, SHELL, METAL, CHIN, PLATE])


def _thigh(shell, side):
    shell.loft([(-55, 46, 45), (-37, 73, 72), (-8, 86, 83), (26, 89, 84),
                (57, 87, 82), (74, 81, 78)], [INK, BOOT, BOOT, SEAM, SEAM, INK], n=20)
    shell.loft([(25, 72, 72), (64, 82, 81, 4), (86, 84, 83, 6),
                (117, 84, 85, 8), (168, 80, 84, 9), (221, 74, 77, 9),
                (280, 67, 68, 7), (324, 58, 60, 6), (349, 55, 55, 4),
                (360, 55, 55, 3), (367, 54, 54, 2), (385, 47, 48, 1)],
               [SEAM, METAL, CHIN, SHELL, SHELL, SHELL, SHELL, CHIN, CHIN, METAL, SEAM, BOOT],
               n=18, power=.93)
    _pivot(shell, (side*86, 42, 0), side, 25)


def _shin(shell, side):
    shell.loft([(-52, 23, 28), (-42, 43, 48), (-19, 54, 55), (3, 55, 55),
                (24, 52, 50), (41, 43, 44), (57, 35, 38)],
               [INK, BOOT, BOOT, SEAM, BOOT, INK, BOOT], n=16)
    _pivot(shell, (side*55, 0, 2), side, 33, mark=True)
    shell.loft([(-37, 15, 13, 36), (-24, 33, 22, 41), (4, 39, 25, 43),
                (23, 35, 21, 43), (43, 26, 15, 39), (56, 13, 9, 33)],
               [SEAM, PLATE, CHIN, PLATE, METAL, BOOT], n=12, power=.84)
    shell.loft([(27, 34, 31), (46, 45, 42, -4), (53, 47, 45, -5),
                (80, 51, 51, -9), (114, 55, 57, -14), (158, 53, 58, -16),
                (199, 48, 53, -15), (260, 38, 41, -11), (317, 31, 33, -5),
                (358, 30, 31), (363, 30, 31), (370, 30, 30), (382, 25, 25)],
               [BOOT, SEAM, PLATE, SHELL, SHELL, SHELL, SHELL, SHELL, SHELL, PLATE,
                SIGNAL, PLATE, SEAM], n=16, power=.9)


def _shoe(shell, side):
    shell.loft([(-62, 21, 20, -24), (-54, 32, 38, -18), (-29, 39, 50, -9),
                (0, 41, 53, -6), (19, 41, 46, -12), (42, 39, 35, -23),
                (66, 39, 30, -30), (110, 47, 24, -36), (137, 50, 23, -38, -side*2),
                (168, 47, 22, -39, -side*6), (188, 36, 17, -40, -side*12),
                (196, 16, 11, -40, -side*14)],
               [INK, BOOT, BOOT, SEAM, SEAM, METAL, PLATE, PLATE, CHIN, CHIN, PLATE, SEAM],
               n=16, power=.7)
    shell.loft([(-65, 27, 7, -61), (-52, 37, 12, -65), (-17, 41, 12, -65),
                (20, 42, 12, -65), (62, 40, 10, -63), (95, 44, 11, -64),
                (130, 51, 12, -65), (155, 51, 12, -64, -side*4),
                (178, 45, 11, -61, -side*9), (193, 34, 9, -56, -side*13),
                (200, 17, 6, -52, -side*13)],
               [INK, BOOT, BOOT, INK, SEAM, INK, BOOT, BOOT, SEAM, BOOT, INK],
               n=14, power=.57)
    _pivot(shell, (41*side, 1, 5), side, 20)


@lru_cache(maxsize=24)
def part(name, side=0):
    """Build the immutable parts once. Posing never rebuilds their topology."""
    section = _Shell()
    if name in ("grip", "palm"):
        _palm(section, side, name == "grip")
    elif side:
        {"arm": _upper_arm, "forearm": _forearm, "thigh": _thigh,
         "shin": _shin, "shoe": _shoe}[name](section, side)
    else:
        {"head": _head, "neck": _neck, "chest": _chest,
         "abdomen": _abdomen, "hips": _hips}[name](section)
    result = section.finish()
    for data in result:
        data.flags.writeable = False
    return result
