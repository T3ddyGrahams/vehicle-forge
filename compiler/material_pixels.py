"""Bake glTF factors once before native compression. Pillow is needed only for images."""
from io import BytesIO


def bake(data, factors, *, linear_rg=False):
    from PIL import Image
    from native_materials import srgb
    with Image.open(BytesIO(data)) as source:
        r,g,b,a = source.convert("RGBA").split()
    if linear_rg:
        # glTF metallic=B, roughness=G. The reference encoder accepts RG.
        channels = (b.point(lambda x: round(x*factors[0])),
                    g.point(lambda x: round(x*factors[1])),
                    Image.new("L",r.size,0), Image.new("L",r.size,255))
    else:
        def linear(x):
            return x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4
        channels = [ch.point([srgb(linear(v/255)*f) for v in range(256)])
                    for ch,f in zip((r,g,b),factors)]
        channels.append(a.point(lambda x: round(x*factors[3])))
    output=BytesIO()
    Image.merge("RGBA",channels).save(output,format="PNG")
    return output.getvalue()


def glass_coverage(diffuse, mask, *, uniform=False):
    """Transfer linear mask R into diffuse alpha, preserving the original sRGB bytes."""
    from PIL import Image, ImageChops
    with Image.open(BytesIO(mask)) as source:
        coverage = source.convert("RGB").getchannel("R")
    with Image.open(BytesIO(diffuse)) as source:
        surface = source.convert("RGBA")
    if coverage.size != surface.size:
        if uniform:
            surface = Image.new("RGBA", coverage.size, surface.getpixel((0, 0)))
        else:
            coverage = coverage.resize(surface.size, Image.Resampling.BILINEAR)
    surface.putalpha(ImageChops.multiply(surface.getchannel("A"), coverage))
    output = BytesIO()
    surface.save(output, "PNG", compress_level=1)
    return output.getvalue()


def grayscale_emission(image):
    from PIL import Image
    gray = image.convert("L")
    return Image.merge("RGBA",(gray,gray,gray,image.convert("RGBA").getchannel("A")))


def _uv_triangles(uv, indices):
    import numpy as np
    points = np.asarray(uv, dtype=float)
    triangles = points[np.asarray(indices).reshape(-1, 3)]
    if not triangles.size or not np.isfinite(triangles).all():
        return None
    triangles -= np.floor(triangles.min(axis=1, keepdims=True))
    if triangles.max() > 2:
        return None
    return triangles


def uv_coverage(size, uv, indices):
    """Rasterise the addressed triangles once, including a single repeat seam."""
    import numpy as np
    from PIL import Image, ImageDraw
    triangles = _uv_triangles(uv, indices)
    if triangles is None:
        return None
    cover = Image.new("1", size)
    draw = ImageDraw.Draw(cover)
    for tri in triangles:
        for x in range(1+int(tri[:,0].max())):
            for y in range(1+int(tri[:,1].max())):
                pixels = np.floor((tri-[x,y])*size).astype(int)
                draw.polygon(pixels.ravel().tolist(), fill=1)
    return np.asarray(cover)


def _filtered_rgb(rgb, points):
    """Sample a repeating sRGB image in linear light. Alpha is independent."""
    import numpy as np
    height, width = rgb.shape[:2]
    base = np.floor(points).astype(int)
    fraction = points - base
    linear = np.zeros((len(points), 3))
    for x, y in ((0, 0), (1, 0), (0, 1), (1, 1)):
        texel = rgb[(base[:, 1]+y) % height, (base[:, 0]+x) % width] / 255.
        weight = np.prod(np.where([x, y], fraction, 1-fraction), axis=1)
        linear += weight[:, None] * np.where(texel <= .04045, texel/12.92, ((texel+.055)/1.055)**2.4)
    return 255 * np.where(linear <= .0031308, 12.92*linear, 1.055*linear**(1/2.4)-.055)


def _emission_edges(cover, triangles):
    """Mark each interior texel once and yield edge probes in bounded batches."""
    import numpy as np
    height, width = cover.shape
    probes, count = [], 0
    for tri in triangles:
        probes.append(tri)
        count += 3
        # Intersect edges with both axes of the sampling grid. Rounding the
        # vertices before rasterisation can miss tiny islands and seam colors.
        for axis in (1, 0):
            a, b, c = tri[np.argsort(tri[:, axis])]
            rows = np.arange(np.ceil(a[axis]), np.floor(c[axis])+1)
            if not rows.size or a[axis] == c[axis]:
                continue
            x = 1-axis
            left = np.interp(rows, [a[axis], c[axis]], [a[x], c[x]])
            right = np.interp(rows, [a[axis], b[axis], c[axis]], [a[x], b[x], c[x]])
            for edge in (left, right):
                probes.append(np.column_stack((edge, rows) if axis else (rows, edge)))
                count += len(rows)
            if axis == 1:  # Fill horizontal spans, splitting at the repeat seam.
                lo = np.ceil(np.minimum(left, right)).astype(int)
                hi = np.floor(np.maximum(left, right)).astype(int)
                for row, start, end in zip(rows.astype(int) % height, lo, hi):
                    if start > end:
                        continue
                    if end-start+1 >= width:
                        cover[row] = True
                    elif end % width < start % width:
                        cover[row, start % width:] = True
                        cover[row, :end % width+1] = True
                    else:
                        cover[row, start % width:end % width+1] = True
        if count >= 32768:
            yield np.concatenate(probes)
            probes, count = [], 0
    if probes:
        yield np.concatenate(probes)


def neutral_emission(image, uv=None, indices=None, *, strip=False):
    """Prefer the selected UV domain even when the atlas is almost grey."""
    import numpy as np
    rgb = np.asarray(image.convert("RGB"))
    if uv is None and indices is None:
        # Without geometry, retain the original mask compression tolerance.
        spread = np.ptp(rgb, axis=2)
        if strip or spread.max()>36 or np.count_nonzero(spread>2)>.01*spread.size:
            return None
        return grayscale_emission(image)
    if uv is None or indices is None:
        return None
    triangles = _uv_triangles(uv, indices)
    if triangles is None:
        return None
    # Texel centres are at (n + .5) / size. Filtered boundaries can receive
    # color from an adjacent texel even when its centre is outside the island.
    triangles = triangles * image.size - .5
    cover = np.zeros(rgb.shape[:2], bool)
    peak = 64 if strip else 20
    for points in _emission_edges(cover, triangles):
        if np.ptp(_filtered_rgb(rgb, points), axis=1).max() > peak + 1e-6:
            return None
    # An entire sub-texel island can lie between pixel centres.
    pixels = rgb[cover] if cover.any() else np.rint(_filtered_rgb(rgb, triangles.reshape(-1, 2)))
    active = np.ptp(pixels, axis=1)
    if np.median(active)>8 or active.max()>peak:
        return None
    if strip and (np.count_nonzero(active>20)>.01*active.size or np.median(pixels.min(axis=1))<96):
        return None
    return grayscale_emission(image)
