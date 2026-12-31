"""GLSL 1.20 vehicle and environment passes in normalized, Y-up world space."""

from studio_environment import GEOMETRY, PANELS

VERTEX = """#version 120
varying vec3 N, P;
varying vec4 T, colour, uv01, uv23, uv45, uv67;
void main(){
    gl_Position=ftransform();
    N=gl_Normal;
    P=gl_Vertex.xyz;
    T=gl_MultiTexCoord4;
    colour=gl_Color;
    uv01=vec4(gl_MultiTexCoord0.xy,gl_MultiTexCoord1.xy);
    uv23=vec4(gl_MultiTexCoord2.xy,gl_MultiTexCoord3.xy);
    uv45=gl_MultiTexCoord5;
    uv67=gl_MultiTexCoord6;
}
"""

COMMON = """
uniform sampler2D sky, depthAtlas;
uniform vec2 skyInfo;
uniform int overhead;
uniform bool useProbe;
uniform vec3 coeff[9];
uniform float height;
""" + GEOMETRY + """
uniform vec3 sun, sunlight, eyePoint, eyeAxis;
uniform bool perspective, glossy, filterSky, useAO, glowHalo, useShadow;
uniform float angle, strength, ambient, reflection, exposure, shadows, softness, texel;
uniform int quality, beamCount;
uniform vec4 beamPos[16], beamDir[16], beamEnergy[16], beamProfile[16];
uniform mat4 shadowVP[4];
const float PI=3.14159265;
vec3 srgb(vec3 x){
    x=max(vec3(0.),x);
    return mix(12.92*x,1.055*pow(x,vec3(1./2.4))-.055,step(vec3(.0031308),x));
}
vec3 displayColour(vec3 c){
    // Linear mids, continuous exponential shoulder and hue-preserving highlights.
    c=max(c*exp2(exposure),vec3(0.));
    float peak=max(c.r,max(c.g,c.b));
    float shoulder=max(0.,peak-.65);
    float compressed=min(.65,peak)+.35*(1.-exp(-shoulder/.35));
    vec3 outRGB=c*(compressed/max(peak,1.e-6));
    return srgb(mix(outRGB,vec3(compressed),.36*(1.-exp(-.12*shoulder))));
}
vec3 studioRay(vec3 p){
    float ca=cos(angle+.7390196),sa=sin(angle+.7390196);
    return vec3(p.x*ca-p.z*sa,p.y,p.z*ca+p.x*sa);
}
vec3 skyRadiance(vec3 r,float rough){
    float u=.5+atan(r.x,r.z)*.15915494;
    float v=.5-asin(clamp(r.y,-1.,1.))*.31830989;
    // Do not turn the longitude wrap into a full-texture footprint.
    // The texture repeats in U, so a continuous equivalent interval is valid.
    if(fwidth(u)>.5 && u<.5)u+=1.;
    vec2 uv=vec2(u,v);
    // Mip footprints are in texels, gloss is a lobe in radians. A constant
    // bias on implicit gradients over-blurs clearcoat on small curved parts.
    float spread=rough*rough;
    float footprint=max(1.,skyInfo.x*spread*.10);
    float mip=filterSky?log2(footprint):0.;
    float implicitWidth=max(1.,length(fwidth(r))*(skyInfo.x*.135));
    float bias=max(-5.,mip-log2(implicitWidth));
    vec3 c=texture2D(sky,uv,bias).rgb;
    if(glossy && quality>0 && rough>.12 && rough<.88 && filterSky){
        vec2 shift=vec2(spread*.029,spread*.054);
        vec2 s=shift*vec2(-1.,1.);
        c=(c*4.+texture2D(sky,uv+shift,bias).rgb+texture2D(sky,uv-shift,bias).rgb+
            texture2D(sky,uv+s,bias).rgb+texture2D(sky,uv-s,bias).rgb)*.125;
    }
    return c*strength;
}
vec3 panorama(vec3 r,float rough){
    if(skyInfo.y>.5)return skyRadiance(studioRay(r),rough);
    float a=angle;
    return skyRadiance(vec3(r.x*cos(a)-r.z*sin(a),r.y,r.z*cos(a)+r.x*sin(a)),rough);
}
vec3 environmentAt(vec3 p,vec3 r,float rough){
    if(skyInfo.y<.5)return panorama(r,rough);
    vec3 origin=studioRay(p-vec3(0.,height+probeHeight,0.));
    vec3 direction=studioRay(r);
    float dist=wallDistance(origin,direction);
    return skyRadiance(normalize(origin+direction*max(.001,dist)),rough);
}
vec3 diffuseProbe(vec3 n){
    vec3 d=skyInfo.y>.5?studioRay(n):vec3(n.x*cos(angle)-n.z*sin(angle),n.y,n.z*cos(angle)+n.x*sin(angle));
    vec3 L=coeff[0]+coeff[1]*d.x+coeff[2]*d.y+coeff[3]*d.z+coeff[4]*d.x*d.y+
           coeff[5]*d.y*d.z+coeff[6]*d.z*d.x+coeff[7]*(3.*d.y*d.y-1.)+coeff[8]*(d.x*d.x-d.z*d.z);
    return max(vec3(0.),L)*strength;
}
float shadowAt(vec3 p,int id){
    if(!useShadow || id<0 || id>=4) return 1.;
    vec4 clip=shadowVP[id]*vec4(p,1.);
    if(clip.w<=0.)return 1.;
    vec3 q=clip.xyz/clip.w*.5+.5;
    if(min(min(q.x,q.y),q.z)<=.001 || max(max(q.x,q.y),q.z)>=.999)return 1.;
    vec2 tile=vec2(mod(float(id),2.),floor(float(id)*.5));
    float z=q.z-(id==0?.0015:.00065);
    vec2 at=(tile+clamp(q.xy,vec2(.016),vec2(.984)))*.5;
    vec2 d=vec2(texel*(.5+softness*3.),0.);
    float visibility=step(z,texture2D(depthAtlas,at).x);
    if(quality>0 && softness>.01){
        visibility+=step(z,texture2D(depthAtlas,at+d).x)+step(z,texture2D(depthAtlas,at-d).x);
        visibility+=step(z,texture2D(depthAtlas,at+d.yx).x)+step(z,texture2D(depthAtlas,at-d.yx).x);
        visibility*=.2;
    }
    return mix(1.,visibility,shadows);
}
vec3 fresnel(vec3 f,float c){return f+(1.-f)*pow(1.-clamp(c,0.,1.),5.);}
vec3 specularGGX(vec3 n,vec3 v,vec3 l,vec3 f0,float rough){
    vec3 h=normalize(l+v);
    float nl=max(0.,dot(n,l)), nv=max(.0001,dot(n,v)), nh=max(0.,dot(n,h));
    float a=max(.003,rough*rough), k=(rough+1.)*(rough+1.)*.125;
    float d=nh*nh*(a*a-1.)+1.;
    float vis=1./max(.00001,4.*mix(nv,1.,k)*mix(nl,1.,k));
    return fresnel(f0,dot(h,v))*(vis*a*a/max(.0000001,PI*d*d));
}
vec3 directLight(vec3 n,vec3 v,vec3 l,vec3 diffuse,vec3 f0,float rough){
    return max(0.,dot(n,l))*(diffuse/PI+specularGGX(n,v,l,f0,rough));
}
vec3 projected(vec3 p,vec3 n,vec3 v,vec3 diffuse,vec3 f0,float rough){
    vec3 sum=vec3(0.);
    for(int i=0;i<16;i++){
        if(i>=beamCount)break;
        vec3 delta=p-beamPos[i].xyz;
        float dist=length(delta);
        if(dist>=beamPos[i].w || dist<.003)continue;
        vec3 ray=delta/dist;
        vec3 axis=beamDir[i].xyz;
        float axial=dot(ray,axis);
        vec4 profile=beamProfile[i];
        float cone=smoothstep(beamDir[i].w,max(beamDir[i].w+.0001,profile.x),axial);
        if(profile.z==1.)cone*=1.-smoothstep(.005,.09,ray.y-axis.y);
        if(cone<.0001)continue;
        float atten=pow(max(.12,dist),-profile.y)*(1.-smoothstep(.62,1.,dist/beamPos[i].w));
        float vis=shadowAt(p,int(profile.w));
        sum+=beamEnergy[i].rgb*beamEnergy[i].w*(cone*atten*vis)*directLight(n,v,-ray,diffuse,f0,rough);
    }
    return sum;
}
"""

FRAGMENT = """#version 120
varying vec3 N, P;
varying vec4 T, colour, uv01, uv23, uv45, uv67;
uniform sampler2D albedoMap, normalMap, packedMap, glowMap, aoMap, specMap, coatMap, opacityMap;
uniform vec4 tint, maps, moreMaps, surface;
uniform vec3 paintResponse;
uniform vec3 emission, specColour;
uniform float normalScale, cutoff, opacity, coatRough, aoStrength;
uniform int lampMask;
uniform bool selected, unlit, specularMap, dielectricPane;
uniform vec3 intensityMask;
uniform int mode;
""" + COMMON + """
vec3 mappedNormal(vec3 n){
    vec3 dp=dFdx(P), dq=dFdy(P);
    vec2 du=dFdx(uv01.zw), dv=dFdy(uv01.zw);
    float det=du.x*dv.y-du.y*dv.x;
    vec3 t=T.xyz;
    float hand=T.w;
    if(abs(hand)<.5){
        if(abs(det)<1.e-12) return n;
        t=(dp*dv.y-dq*du.y)/det;
        hand=sign(dot(cross(n,t),(dq*du.x-dp*dv.x)/det));
    }
    t-=n*dot(n,t);
    if(dot(t,t)<1.e-15) return n;
    t=normalize(t);
    vec3 m=texture2D(normalMap,uv01.zw).xyz*2.-1.;
    return normalize(n*m.z+(t*m.x+cross(n,t)*hand*m.y)*normalScale);
}
void main(){
    if(mode==3){gl_FragColor=tint;return;}
    if(mode==4){
        vec4 texelValue=lampMask>0?texture2D(glowMap,lampMask==1?uv23.zw:uv01.xy):vec4(1.);
        vec3 lamp=texelValue.rgb;
        if(lampMask==3){
            // Match the native led_mask thresholds in the authored sRGB domain.
            vec3 code=srgb(lamp);
            float lo=min(code.r,min(code.g,code.b)),hi=max(code.r,max(code.g,code.b));
            float neutral=clamp(1.-12.*(hi-lo),0.,1.);
            float mask=clamp((lo-135./255.)*4.,0.,1.)*neutral*texelValue.a;
            lamp=vec3(mask<=.04045?mask/12.92:pow((mask+.055)/1.055,2.4));
        }
        if(max(lamp.r,max(lamp.g,lamp.b))<.002) discard;
        gl_FragColor=vec4(displayColour(tint.rgb*lamp),1.);return;
    }
    if(mode==2){gl_FragColor=vec4(selected?vec3(.28,1.,.84):vec3(.68,.77,.82),opacity);return;}
    vec3 n=normalize(N);
    if(mode==0 && maps.y>.5) n=mappedNormal(n);
    if(!gl_FrontFacing)n=-n;
    vec3 v=perspective?normalize(eyePoint-P):eyeAxis;
    vec4 base=tint*colour;
    vec3 paint=mode==0?paintResponse:vec3(1.,1.,0.);
    float metal=surface.x,rough=surface.y,intensity=surface.z,coat=surface.w,ao=1.;
    vec3 glow=emission;
    if(mode==1){
        base=vec4(.42,.44,.47,1.);
        metal=0.; rough=.76; glow=vec3(0.);coat=0.;intensity=1.;
    }else{
        if(maps.x>.5)base*=texture2D(albedoMap,uv01.xy);
        if(maps.z>.5){
            vec4 mask=texture2D(packedMap,uv23.xy);
            if(specularMap)intensity*=max(0.,dot(mask.rgb,intensityMask));
            else{metal*=mask.b;rough*=mask.g;}
        }
        if(maps.w>.5)glow*=texture2D(glowMap,uv23.zw).rgb;
        if(moreMaps.x>.5 && useAO)ao=mix(1.,texture2D(aoMap,uv45.xy).r,aoStrength);
        if(moreMaps.y>.5){
            float a=texture2D(specMap,uv45.zw).a;
            if(paint.z>.5){metal*=1.-a;intensity=mix(intensity,1.,a);}
            else intensity*=a;
        }
        if(moreMaps.z>.5)coat*=texture2D(coatMap,uv67.xy).r;
        if(moreMaps.w>.5)base.a*=texture2D(opacityMap,uv67.zw).r;
        if(cutoff>=0. && base.a<cutoff)discard;
    }
    if(selected)base.rgb=mix(base.rgb,vec3(.03,.72,.56),.48);
    rough=clamp(rough,.055,1.);
    vec3 r=reflect(-v,n);
    float nv=clamp(dot(n,v),0.,1.);
    vec3 f0=mix(clamp(.04*intensity*specColour,0.,1.),base.rgb,metal);
    vec3 f=f0+(max(vec3(1.-rough),f0)-f0)*paint.y*pow(1.-nv,5.);
    // The alpha of a clear pane describes its extinction. A regular diffuse
    // lobe here would scatter the light like paint across the whole window.
    float transmission=dielectricPane && mode==0 && !unlit ? 1.-smoothstep(.23,1.,base.a) : 0.;
    vec3 diffuse=base.rgb*(1.-metal)*(1.-f)*mix(1.,rough*rough*.12,transmission);
    vec3 hemi=mix(vec3(.23,.24,.26),vec3(.89,.94,1.),clamp(.65*n.y+.5,0.,1.));
    vec3 irradiance=ambient*(useProbe?diffuseProbe(n):(.62*hemi+.38*panorama(n,1.)));
    if(useAO && overhead>=0){
        float open=shadowAt(P+n*.012+vec3(0.,.019,0.),overhead);
        // Sky visibility is most meaningful for upward-facing surfaces.
        // On a vertical panel an overhead mirror hides very little of the
        // diffuse hemisphere. Avoid painting its silhouette down the door.
        float weight=.14+.86*smoothstep(-.05,.55,n.y);
        ao*=mix(1.,mix(.32,1.,open),weight);
    }
    vec3 c=diffuse*irradiance*ao+environmentAt(P,r,rough)*f*reflection*paint.x*(1.-.56*rough)*ao;
    float shade=shadowAt(P+n*.004,0);
    c+=directLight(n,v,sun,diffuse,f0,rough)*sunlight*shade;
    if(coat>0.){
        float fc=mix(.04,fresnel(vec3(.04),nv).r,paint.y)*coat;
        c=c*(1.-fc)+environmentAt(P,r,coatRough)*fc*reflection*paint.x+
            specularGGX(n,v,sun,vec3(.04),coatRough)*coat*sunlight*shade*max(0.,dot(n,sun));
    }
    if(unlit && mode==0)c=base.rgb;
    else if(beamCount>0)c+=projected(P,n,v,diffuse,f0,rough);
    if(glowHalo && mode==0){
        // Lens scatter over the adjacent fascia, bounded in vehicle space.
        for(int i=0;i<16;i++){
            if(i>=beamCount)break;
            vec3 d=P-beamPos[i].xyz;
            vec3 axis=beamDir[i].xyz;
            float facing=max(0.,dot(v,axis))*max(0.,dot(n,axis));
            c+=beamEnergy[i].rgb*min(1.,beamEnergy[i].w)*facing*exp(-dot(d,d)*72.)*.27;
        }
    }
    float alpha=opacity<0.?base.a:opacity;
    if(transmission>0. && opacity<0.){
        // Narrow reflections from both interfaces survive the alpha blend,
        // with Fresnel taking precedence at shallow incidence. Zero alpha
        // remains a real cutout when authored as such.
        float F=clamp(dot(f,vec3(.333333)),0.,1.);
        float coverage=smoothstep(.0,.08,base.a);
        alpha=clamp(base.a+transmission*coverage*F,0.,1.);
        c+=f*environmentAt(P,r,rough)*reflection*paint.x*transmission*
           max(.0,1./max(alpha,.06)-1.);
    }
    // Inner faces look into the cabin rather than an unobstructed
    // environment. Reflecting the full studio on the rear interface of a
    // two-sided pane would double every strip through the windscreen.
    if(!gl_FrontFacing && transmission>0.)c*=1.-transmission;
    gl_FragColor=vec4(displayColour(c+glow),alpha);
}
"""

WORLD_VERTEX = """#version 120
varying vec3 nearPoint, farPoint;
void main(){
    gl_Position=vec4(gl_Vertex.xy,.9999,1.);
    vec4 a=gl_ModelViewProjectionMatrixInverse*vec4(gl_Vertex.xy,-1.,1.);
    vec4 b=gl_ModelViewProjectionMatrixInverse*vec4(gl_Vertex.xy,1.,1.);
    nearPoint=a.xyz/a.w;
    farPoint=b.xyz/b.w;
}
"""

WORLD_FRAGMENT = """#version 120
varying vec3 nearPoint, farPoint;
uniform sampler2D grain, groundMirror;
uniform bool hasMirror, photograph;
uniform vec3 footprint;
uniform float lift;
uniform int contacts;
uniform vec4 patches[8];
uniform vec2 forwardDir, centerXZ;
uniform float units, wet, grit, floorLight, floorReflection, background;
uniform int floorKind;
uniform bool studio, stripes, showSun, backdropVisible;
uniform vec2 screenSize;
""" + COMMON + PANELS + """
vec3 road(vec3 p,vec3 ray,vec3 backdrop){
    vec2 side=vec2(-forwardDir.y,forwardDir.x);
    vec2 uv=vec2(dot(p.xz,side),dot(p.xz,forwardDir))/units;
    vec4 large=texture2D(grain,uv*.073);
    vec4 noise=texture2D(grain,uv*.39);
    vec4 micro=texture2D(grain,uv*1.72);
    float detail=.25*large.b+.55*noise.b+.2*micro.b;
    vec3 surface=vec3(.055,.058,.066);
    bool polished=floorKind==0 && skyInfo.y>.5;
    if(floorKind==0)surface=polished?vec3(.145,.148,.156):vec3(.26,.28,.31);
    if(floorKind==3)surface=vec3(.33,.32,.3);
    if(floorKind==4)surface=vec3(.028,.03,.037);
    float textureScale=floorKind==0?.12:(floorKind==3?.48:1.);
    surface*=max(.15,1.+textureScale*(detail-.5)*2.95);
    if(polished)surface*=1.+.27*(noise.a-.5)+.39*(large.a-.5)+.14*(micro.a-.5);
    float paint=0.;
    if(stripes){
        float width=max(.004,fwidth(uv.x));
        float distanceToLine=abs(abs(uv.x)-1.86);
        paint=1.-smoothstep(.055-width,.055+width,distanceToLine+.009*(noise.b-.5));
        if(uv.x<0.)paint*=step(2.4,mod(uv.y+1.,6.));
        surface=mix(surface,uv.x<0.?vec3(.82,.56,.11):vec3(.78),paint*(.86+.25*micro.g));
    }
    float water=wet*clamp(.73+1.07*(large.a-.42)+.31*(noise.a-.5),0.,1.);
    vec2 perturb=(noise.rg-.5)*.24+(micro.rg-.5)*.31;
    vec3 n=normalize(vec3(0.,1.,0.)+vec3(perturb.x,0.,perturb.y)*textureScale*(1.-water*.9));
    vec3 v=-ray;
    float nv=clamp(dot(n,v),0.,1.);
    float rough=clamp(grit+textureScale*(detail-.5)*.46-water*.17,.045,1.);
    vec3 diffuse=surface*(1.-water*.39)*floorLight;
    vec3 f0=vec3(mix(polished?.043:.028,.058,water))*floorReflection;
    vec3 lights=directLight(n,v,sun,diffuse,f0,rough)*sunlight*shadowAt(p,0);
    vec3 base=diffuse*ambient*(useProbe?diffuseProbe(vec3(0.,1.,0.)):
                          mix(vec3(.58,.65,.78),panorama(vec3(.04,.998,.02),1.),.24));
    if(polished){
        // Falloff across the floor beneath the studio's long ceiling panels.
        vec3 location=studioRay(p);
        float edge=abs(location.x)-1.48;
        float pool=exp(-edge*edge*.95-location.z*location.z*.075);
        base*=.43+.86*pool;
    }
    vec3 reflected=environmentAt(p,reflect(ray,n),rough)*fresnel(f0,nv)*mix(polished?.86:.09,1.,water)*
                      (1.-.7*rough)*reflection*floorReflection;
    vec2 q=(p.xz-centerXZ)/max(footprint.xz,vec2(.02));
    float liftFade=exp(-lift/max(.03,footprint.y*.4));
    float contact=liftFade*exp(-dot(q*q,q*q)*.68);
    float tyre=0.;
    if(shadows>.0 && useAO){
        for(int i=0;i<8;i++){
            if(i>=contacts)break;
            vec2 d=(p.xz-patches[i].xy)/patches[i].zw;
            float radius=dot(d,d);
            tyre=max(tyre,.58*exp(-radius*1.65)+.42*exp(-radius*.27));
        }
    }
    // The rough substrate scatters the return from the same world-space
    // floor. The coverage channel contains its projected silhouette.
    if(hasMirror){
        vec2 shift=(noise.rg-.5)*vec2(.002,.006)+(large.rg-.5)*vec2(.001,.004);
        float surfaceScatter=water*(1.-grit);
        vec2 st=gl_FragCoord.xy/screenSize+shift*(rough+surfaceScatter);
        float blur=clamp(rough*rough*16.+surfaceScatter*2.7,0.,4.6);
        vec4 mirror=texture2D(groundMirror,st,blur);
        vec2 fall=vec2(0.,(rough+surfaceScatter)*.012);
        mirror=.5*mirror+.25*(texture2D(groundMirror,st+fall,blur)+texture2D(groundMirror,st-fall,blur));
        vec3 fres=fresnel(f0,nv)*pow(1.-rough,1.52)*reflection*floorReflection*(1.-.55*water);
        reflected=reflected*(1.-mirror.a)+mirror.rgb*fres;
        base*=1.-mirror.a*min(.80,fres.r);
        lights*=1.-mirror.a*shadows*.83;
    }
    float cavity=clamp(1.-shadows*(contact+tyre*liftFade),.018,1.);
    vec3 c=(base+reflected+lights)*cavity;
    // Substrate and a smoother dielectric water film reflect at different angles.
    vec3 beam=projected(p,n,v,diffuse,f0,rough);
    if(water>.01 && beamCount>0 && quality>0){
        vec3 film=normalize(vec3(perturb.x*.18,1.,perturb.y*.18));
        beam+=water*projected(p,film,v,vec3(0.),vec3(.02)*floorReflection,max(.08,rough*.63));
    }
    c+=beam;
    if(skyInfo.y>.5)return c*(1.-.52*smoothstep(2.1,4.7,length(p.xz)));
    float haze=photograph?smoothstep(2.2,9.,length(p.xz)):
                          smoothstep(studio?2.:7.,studio?8.:32.,length(p.xz));
    return mix(c,backdrop,haze);
}
// Level orthographic views have no vanishing point. Rays below the
// floor are entirely outside the room and have no forward plane hit.
// Extend the studio wall underneath as a matte section, with the
// contact line computed from the current vehicle and visible wheel hubs.
vec3 levelStudio(vec3 ray){
    vec2 side=vec2(-ray.z,ray.x);
    vec2 eye=nearPoint.xz-centerXZ;
    float across=dot(eye,side);
    float up=nearPoint.y-height;
    vec3 c=studioWall(vec2(across,max(0.,up)),false);
    if(floorKind!=6 && up<0.){
        vec2 st=vec2(across,-up);
        float span=dot(abs(side),footprint.xz);
        float reach=exp(-pow(abs(across)/max(.02,span),4.));
        float localContact=0.;
        if(useAO){
            for(int i=0;i<8;i++){
                if(i>=contacts)break;
                float rel=dot(nearPoint.xz-patches[i].xy,side);
                float spread=max(.003,dot(abs(side),patches[i].zw));
                localContact=max(localContact,exp(-rel*rel/(spread*spread)));
            }
        }
        float fade=exp(up/max(.02,.24*footprint.y))*exp(-lift/max(.02,footprint.y));
        float occlusion=clamp(shadows*fade*(.77*reach+.45*localContact),0.,.97);
        float ramp=1.-exp(8.*up);
        c=mix(c,vec3(.045,.047,.052)*panelTexture(st)*floorLight,ramp)*(1.-occlusion);
    }
    return c*strength*background;
}
void main(){
    vec3 ray=normalize(farPoint-nearPoint);
    vec3 c;
    float roomDepth=1.e5;
    if(skyInfo.y>.5){
        vec3 origin=studioRay(nearPoint-vec3(0.,height+probeHeight,0.));
        vec3 direction=studioRay(ray);
        roomDepth=wallDistance(origin,direction);
        vec3 hit=origin+direction*roomDepth;
        // For inspection hide only the direct view of the photographic
        // lighting rig. The vehicle continues to sample the full HDR map.
        if(!perspective && skyInfo.y<1.5 && abs(ray.y)<.0001){
            c=levelStudio(ray);
            roomDepth=max(0.,dot(-nearPoint,ray))+max(roomSize.x,roomSize.z);
        }else{
            c=skyRadiance(normalize(hit),0.)*background;
        }
    }else if(studio){
        float wall=smoothstep(-.4,.72,ray.y+.42);
        c=mix(vec3(.12,.14,.175),vec3(.42,.47,.54),wall)*strength*background;
    }else{
        c=panorama(ray,0.)*background;
        float a=max(0.,dot(ray,sun));
        if(!photograph)c+=sunlight*background*(.07*pow(a,72.)+2.*pow(a,4000.));
    }
    if(!backdropVisible)c=vec3(.018,.021,.027);
    float depth=roomDepth;
    // Continue the skyline to the vanishing point behind the distant road.
    if(!photograph && !studio && floorKind!=6 && ray.y<0. && perspective && backdropVisible){
        vec3 horizon=panorama(normalize(vec3(ray.x,-.075,ray.z)),.8);
        c=mix(c,horizon*background,smoothstep(0.,.19,-ray.y));
    }
    if(ray.y<-.00001 && floorKind!=6){
        float t=(height-nearPoint.y)/ray.y;
        if(t>0.){
            vec3 p=nearPoint+ray*t;
            if(t<=roomDepth+.0004 && length(p.xz)<44.){
                c=road(p,ray,c);
                depth=t;
            }
        }
    }
    if(glowHalo){
        for(int i=0;i<16;i++){
            if(i>=beamCount)break;
            vec3 d=beamPos[i].xyz-nearPoint;
            float t=dot(d,ray);
            if(t<=0. || t>=depth)continue;
            float halo=dot(-ray,beamDir[i].xyz);
            vec3 r=d-t*ray;
            c+=beamEnergy[i].rgb*max(0.,halo)*exp(-dot(r,r)*95.)*.21;
        }
    }
    c=displayColour(c);
    if(showSun){
        vec2 screen=gl_FragCoord.xy-vec2(47.,screenSize.y-47.);
        vec3 dir=mat3(gl_ModelViewMatrix)*sun;
        if(length(screen)<34.)c=mix(c,vec3(.06,.085,.12),.76);
        if(abs(length(screen)-31.)<1.)c=vec3(.62);
        if(length(screen-dir.xy*25.)<5.)c=dir.z>0.?vec3(1.,.79,.25):vec3(.98,.51,.22);
    }
    gl_FragColor=vec4(c,1.);
}
"""
