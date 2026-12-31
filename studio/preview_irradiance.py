"""Lambertian diffuse irradiance from a linear equirectangular panorama.

The real SH basis is in y-up order. For each band the squared norm is
4pi/(2l+1). The clamped cosine coefficients divided by pi are 1, 2/3 and
1/4. The shader receives pre-scaled coefficients in that same order.
"""
import numpy as np
from OpenGL import GL as g
from OpenGL.error import GLError


def coefficients(image):
    h,w,_=image.shape
    theta=(np.arange(h,dtype="d")[:,None]+.5)*(np.pi/h)
    phi=(np.arange(w,dtype="d")[None,:]+.5)*(2.*np.pi/w)-np.pi
    y=np.broadcast_to(np.cos(theta),(h,w))
    x,z=np.sin(theta)*np.sin(phi),np.sin(theta)*np.cos(phi)
    # Weight full texel bands by their solid angle, including both poles.
    weight=np.broadcast_to(np.sin(theta),(h,w))
    scale=weight.sum()
    basis=np.stack((np.ones_like(x),2.*x,2.*y,2.*z,
                    3.75*x*y,3.75*y*z,3.75*z*x,
                    .3125*(3.*y*y-1.),.9375*(x*x-z*z)))
    matrix=(basis*weight[None,:,:]/scale).reshape(9,-1)
    result=matrix@np.asarray(image[:,:,:3],dtype="d").reshape(-1,3)
    return np.ascontiguousarray(result,dtype="f")


def probe(handle,width):
    """Read only one small mip on map creation, never during an orbit or edit."""
    mip=max(0,int(np.log2(width))-6)
    try:
        g.glBindTexture(g.GL_TEXTURE_2D,handle)
        w=int(g.glGetTexLevelParameteriv(g.GL_TEXTURE_2D,mip,g.GL_TEXTURE_WIDTH))
        h=int(g.glGetTexLevelParameteriv(g.GL_TEXTURE_2D,mip,g.GL_TEXTURE_HEIGHT))
        if not (32<=w<=128 and 16<=h<=64):return None
        image=np.empty((h,w,3),"f")
        g.glGetTexImage(g.GL_TEXTURE_2D,mip,g.GL_RGB,g.GL_FLOAT,image)
        if np.isfinite(image).all():return coefficients(image)
    except (RuntimeError,GLError,ValueError):
        return None
