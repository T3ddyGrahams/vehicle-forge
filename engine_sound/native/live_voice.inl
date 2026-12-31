// SPDX-License-Identifier: GPL-3.0-only
// Optional adapter compiled in the same translation unit as Qurt23's DSP.
// This keeps the standalone preview ABI and physical model unchanged.
#include "live_voice.hpp"
#include <stdexcept>

namespace vf_engine {
namespace {
constexpr double interval = frames / SR;
bool in_range(double x, double low, double high) noexcept {
    return std::isfinite(x) && x >= low && x <= high;
}
Params physical(const Preset& preset) noexcept {
    Params p{};
    static_assert(sizeof(p)==sizeof(preset.physics));
    std::memcpy(&p,preset.physics.data(),sizeof(p));
    return p;
}
bool good_reading(const Reading& r) noexcept {
    return in_range(r.rpm,0,30000) && in_range(r.speed_mps,0,500) &&
           in_range(r.throttle,-1,1) && in_range(r.brake,0,1) &&
           in_range(r.right,-120,120) && in_range(r.forward,-120,120) &&
           in_range(r.height,-120,120) && in_range(r.yaw,-20,20);
}
double smooth(double old, double value, double seconds) noexcept {
    return old + (value-old)*(1-std::exp(-interval/seconds));
}
} // namespace

bool valid(const Preset& v) noexcept {
    const auto p=physical(v);
    #include "vf_engine_ranges.inc"
    if (p.cylinders!=std::floor(p.cylinders) || p.rod<=.5*p.stroke ||
        (p.cylinders>6 && p.cylinders!=8 && p.cylinders!=10 && p.cylinders!=12)) return false;
    for (int i=0;i<MAXCYL;++i) {
        if (p.bank[i]!=0 && p.bank[i]!=1) return false;
        if (i>=p.cylinders && (p.fire_deg[i]!=0 || p.bank[i]!=0)) return false;
        if (i>0 && i<p.cylinders && p.fire_deg[i]<=p.fire_deg[i-1]) return false;
    }
    return p.fire_deg[0]==0 && in_range(v.idle,450,1600) &&
           in_range(v.source_idle,400,2000) && in_range(v.source_red,2500,30000) &&
           in_range(v.crank,80,600) && in_range(v.flare,500,4000) &&
           in_range(v.flare_seconds,.1,10) && in_range(v.catch_seconds,.05,1) &&
           in_range(v.shift_ms,20,1000) && in_range(v.cut,0,1) &&
           in_range(v.blip,0,1) && in_range(v.blip_ms,10,1000) &&
           in_range(v.limiter_hz,1,60) && in_range(v.limiter_depth,0,1) &&
           in_range(v.limiter_drop,0,1000) && in_range(v.torque,50,1600);
}

struct Voice::State {
    Preset preset;
    Engine engine;
    Reading last{};
    bool acquired=false, running=false;
    double low, high, settled=0, target=0, rpm=0, pedal=0, demand=0, torque=0;
    double cut_seconds=0, shift_rest=0, blip_seconds=0, strike=0, limiter=0;
    double crank_seconds=0, flare_seconds=100, overrun=0, spin_down=0, fade=0;

    explicit State(const Preset& v):preset(v),engine(physical(v)),low(v.source_idle),high(v.source_red) {
        engine.heat=.5;
        engine.load=.25;
        engine.temperatures();
    }

    void observe(const Reading& r) {
        const double seconds=.001*static_cast<double>(r.time_ms-last.time_ms);
        const bool near=acquired && seconds>0 && seconds<=.25;
        const double change=near ? r.rpm-last.rpm : 0;
        const double accel=near ? (r.speed_mps-last.speed_mps)/seconds : 0;
        const bool accelerating=r.throttle>=0 ? r.throttle>.05 : accel>.6;
        // The powertrain reports its own raw RPM. Learn a stable idle and
        // upper range, then interpolate onto this imported engine's limits.
        settled=near && r.running && r.speed_mps<.4f && !accelerating &&
                std::abs(change)<16 && in_range(r.rpm,400,1600) ? settled+seconds : 0;
        if (settled>.8) low=r.rpm;
        high=std::max(high,static_cast<double>(r.rpm));
        const double normalized=std::clamp((r.rpm-low)/(high-low),0.,1.);
        target=r.running ? preset.idle+normalized*(engine.p.red-preset.idle) : 0;
        // Vehicle input values, not raw keyboard keys. Acceleration is an
        // estimate only when the title has no pedal sample for this entity.
        const double inferred=std::max(accel/4.,near ? change/seconds/6000. : 0.);
        demand=r.brake>.1f ? 0. : r.throttle>=0 ? r.throttle : std::clamp(inferred,0.,1.);
        if (r.speed_mps<.4f && change<0) demand=0;
        if (near && running && r.running && r.speed_mps>6 && shift_rest<=0) {
            if (change<-std::max(410.,.063*last.rpm) && last.rpm>=2800 &&
                r.rpm>=.48*last.rpm && r.speed_mps>=last.speed_mps-.3f && r.brake<.1f &&
                (demand>.25 || pedal>.25 || r.throttle<0)) {
                cut_seconds=.00065*preset.shift_ms;
                shift_rest=.38;
                strike=.4;
            } else if (change>std::max(250.,.06*last.rpm) && demand<.3 && r.speed_mps<=last.speed_mps+.14f) {
                blip_seconds=.001*preset.blip_ms;
                shift_rest=.2;
            }
        }
        if (!running && r.running) {
            flare_seconds=acquired && r.speed_mps<2 ? 0. : 100.;
            if (flare_seconds>0) rpm=target;
            spin_down=0;
        } else if (running && !r.running) {
            spin_down=.4;
            cut_seconds=blip_seconds=shift_rest=limiter=0;
        }
        running=r.running;
        last=r;
        acquired=true;
    }

    bool render(const Reading& r, Block& output) {
        output.fill(0);
        if (!good_reading(r)) return false;
        if (!acquired || last.time_ms!=r.time_ms) observe(r);
        crank_seconds=!running && r.speed_mps<2 && r.throttle>.04f ? crank_seconds+interval : 0.;
        const bool starter=crank_seconds>=.15 && crank_seconds<=1.55;
        if (!running && !starter && spin_down<=0) {
            rpm=fade=pedal=0;
            return false;
        }
        double wanted=demand, aim=target;
        if (running && flare_seconds<3*preset.flare_seconds) {
            const double k=std::min(1.,flare_seconds/preset.catch_seconds);
            const double flare=preset.idle+(preset.flare-preset.idle)*std::exp(-3*flare_seconds/preset.flare_seconds);
            aim=std::max(aim,flare)*k*k*(3-2*k);
            wanted=std::max(wanted,.4*std::max(0.,1.-flare_seconds/.9));
            flare_seconds+=interval;
        }
        const double before=rpm;
        rpm=smooth(rpm,starter ? preset.crank : aim,running ? .033 : starter ? .05 : .18);
        if (running && blip_seconds>0) wanted=std::max(wanted,preset.blip);
        double cut=cut_seconds>0 ? preset.cut : 0.;
        if (running && wanted>.3 && r.speed_mps<11 && r.rpm>=high-5) {
            const double phase=std::fmod(limiter*preset.limiter_hz,1.);
            cut=std::max(cut,phase<.5 ? preset.limiter_depth : 0.);
            rpm-=preset.limiter_drop*(phase<.5 ? 2*phase : 2-2*phase);
            limiter+=interval;
        } else limiter=0;
        rpm=std::clamp(rpm,0.,engine.p.red);
        cut_seconds-=interval;
        blip_seconds-=interval;
        shift_rest-=interval;
        spin_down-=interval;
        // Actual pressure/torque arrives from the previous block's cylinder
        // model. Use it as feedback when only acceleration is available.
        if (r.throttle<0 && wanted>.01) wanted=std::clamp(wanted+.12*(wanted-torque/preset.torque),0.,1.);
        pedal=smooth(pedal,running ? wanted : 0.,wanted>pedal ? .09 : .05);
        overrun=running && pedal<.03 && rpm>engine.p.overrun_cut_rpm ? overrun+interval : 0;
        Input input{before,rpm,pedal*(1.-.75*cut),running && overrun<.12 ? 1. : 0.,
                    1.-cut,starter ? 1. : 0.,r.interior ? 1. : 0.,r.right,r.forward,r.height,r.yaw,
                    strike,.8,0.,0.,0.};
        strike=0;
        engine.render(input,static_cast<int>(frames),output.data(),nullptr);
        torque=engine.meter[6];
        const double from=fade;
        fade=std::clamp(fade+(running || starter ? .25 : -.04),0.,1.);
        for (std::size_t i=0;i<output.size();++i) {
            if (!std::isfinite(output[i])) { output.fill(0); return false; }
            output[i]*=static_cast<float>(from+(fade-from)*static_cast<double>(i/2+1)/frames);
        }
        return true;
    }
};

Voice::Voice(const Preset& preset) {
    if (!valid(preset)) throw std::invalid_argument("Invalid engine parameters");
    state_=std::make_unique<State>(preset);
}
Voice::~Voice() = default;
bool Voice::render(const Reading& r, Block& output) { return state_->render(r,output); }
double Voice::output_rpm() const noexcept { return state_->rpm; }
double Voice::throttle() const noexcept { return state_->pedal; }

} // namespace vf_engine
