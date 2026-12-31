"""Convert addressed source emitters into native, electrically switched masks.

The material seen with the circuit off and its luminous mask are distinct.
Neither the road projector nor a source colour is a brightness control.
"""
import hashlib

import numpy as np


# Median linear Y in the occupied UVs of *textured* production signal
# masks, grouped by function. Omit solid white inputs. Use only for
# electrically bound surfaces, never for paint, marker trim or cabin LEDs.
# A high beam using the same optical housing has the same calibrated lens.
# The rear indicator median (0.861) is within one 8-bit step of the front.
_LINEAR_TARGET = {"low": .872, "high": .872, "daytime": .886,
                  "indicator": .862, "side": .814, "reverse": .846,
                  "brake": .846, "tail": .846}


def _linear(x):
    return np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)


_LIGHT = _linear(np.arange(256) / 255.)


def profile(role, pixels, digest):
    """Describe one switch, based on covered texels only, independent of atlas padding."""
    if role not in _LINEAR_TARGET or not len(pixels):
        return None
    # Electrical switches already supply their own chromaticity. Use the
    # dominant component as intensity, including red with BC colour bleed.
    # Do not feed GTA's R-only intensity through a second luma conversion.
    level = pixels[:, :3].max(axis=1)
    histogram = np.bincount(level, minlength=256)
    energy = np.cumsum(histogram * _LIGHT)
    if not energy[-1]:
        return None
    # The emitter's energy median rejects black holes in a lens and isolated
    # highlights. Preserve the original range when already at stock output.
    source = int(np.searchsorted(energy, energy[-1] * .5))
    # Do not let a nearly black compression residue set the exposure.
    # This is the first nonzero 6-bit channel step decoded from BC1.
    if source < 255 // 63:
        return None
    return f"{digest}.{role}.{source}"


def calibrated(original, data, proof):
    """Make a bounded, monotone sRGB mask, with exact black, white and independent alpha."""
    from PIL import Image, ImageChops
    digest, role, source = proof.split(".")
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Switched lamp texture changed since UV analysis")
    if role not in _LINEAR_TARGET or len(source)>3 or not source.isdecimal() or not 4 <= int(source) <= 255:
        raise ValueError("Invalid switch mask measurement")
    red, green, blue, alpha = original.convert("RGBA").split()
    level = ImageChops.lighter(red, ImageChops.lighter(green, blue))
    ref, target = _LIGHT[int(source)], _LINEAR_TARGET[role]
    if ref < target:
        # In linear light, map the measured energy median onto the native
        # response with a shoulder that retains highlights instead of clipping.
        k = ref * (1. - target) / (target * (1. - ref))
        x = _LIGHT / (_LIGHT + k * (1. - _LIGHT))
        y = np.where(x <= .0031308, 12.92*x, 1.055*x**(1/2.4) - .055)
        level = level.point(np.rint(y * 255).astype(np.uint8).tolist())
    return Image.merge("RGBA", (level, level, level, alpha))


def island_colour(source, doc, data, prim, mat, ids, images, *, rear=False, dedicated=False):
    """Classify luminous texels used by this island, never the whole texture."""
    from io import BytesIO
    from complex_drawable import material_uv
    from glb_geometry import primitive_streams
    from light_assignments import mapped_texture, triangles
    from material_pixels import uv_coverage
    from PIL import Image
    if "COLOR_0" in prim["attributes"] or mat.get("_authoredEmission"):
        return
    tint = np.asarray(mat.get("emissiveFactor", [0.]*3),float)
    if tint.shape != (3,) or not np.isfinite(tint).all() or tint.max() <= 0:
        return
    ref = mat.get("emissiveTexture")
    if ref:
        i = ref["index"]
        if i not in images:
            with Image.open(BytesIO(mapped_texture(source,doc,data,ref))) as image:
                images[i] = image.convert("RGBA")
        im = images[i]
        streams = primitive_streams(doc,data,prim)[3]
        uv = np.asarray(material_uv({"emissiveTexture":ref},streams)["TEXCOORD_0"])
        faces = triangles(doc,data,prim)
        faces = faces[np.isin(faces,ids).all(1)]
        mask = uv_coverage(im.size,uv,faces) if faces.size else None
        if mask is None or not mask.any():
            return
        rgba = np.asarray(im)[mask]
        pixels = rgba[(rgba[:,3]>0) & (rgba[:,:3].max(1)>32),:3].astype(float)/255.
        if not pixels.size:
            return
        if rear:
            # glTF emission factors are linear. Decode sampled sRGB before
            # combining, including non-white factors on neutral masks.
            sampled = _linear(pixels)
            tone = rear_colour(sampled * tint, dedicated=dedicated)
            # Some sources reuse the orange of the lens as the diffuse
            # tint. Multiplication then looks red although both independently
            # encode amber. Keep original texels and change the class only.
            if (tone != "amber" and rear_colour(tint[None,:])=="amber"
                    and rear_colour(sampled)=="amber"):
                return "amber"
            return tone
        tint = tint**(1/2.4) * pixels
    else:
        if rear:
            return rear_colour(tint[None,:])
        tint = tint[None,:]**(1/2.4)
    r,g,b = tint.T
    mx = tint.max(1)
    neutral = tint.min(1) >= .9*mx
    amber = (r >= 1.07*g) & (g >= .33*r) & (b <= .7*g)
    if amber.mean() >= .85:
        return "amber"
    if neutral.mean() >= .95:
        return "neutral"


def rear_colour(rgb, *, dedicated=False):
    """Dominant linear energy, with a gap between red and amber evidence."""
    values = np.asarray(rgb, dtype=float)
    if values.ndim!=2 or values.shape[1]!=3 or not values.size:
        return
    if not np.isfinite(values).all() or np.min(values)<0:
        return
    r,g,b = values.T
    light = values.max(axis=1)
    total = light.sum()
    if not total:
        return
    neutral = values.min(axis=1)>=.80*light
    red = (g<=.15*r) & (b<=.10*r)
    amber = (g>.16*r) & (g<=.85*r) & (b<.70*g)
    for name,mask in (("red",red), ("amber",amber), ("neutral",neutral)):
        if light[mask].sum()>=.85*total:
            return name
    # Block-compressed red lens shading often straddles the boundary.
    # Require consistent red hue over the whole occupied area and bound
    # the energy of the green halo. A red/amber split must stay undecided.
    if (g.sum()<=.135*r.sum() and b.sum()<=.10*r.sum() and
            light[(g<=.22*r)&(b<=.13*r)].sum()>=.90*total):
        return "red"
    # Allow nearly white specular detail on a dedicated turn texture only.
    # Do not infer an unlabelled light or tint a white strip from this.
    if (dedicated and light[amber].sum()>=.55*total and light[red].sum()<.05*total
            and .18*r.sum()<g.sum()<=.80*r.sum() and b.sum()<.70*g.sum()):
        return "amber"
