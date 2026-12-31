// SPDX-License-Identifier: GPL-3.0-only
// Physical engine sound synthesis. No recordings: gas exchange of every cylinder at crank-angle resolution,
// travelling pressure waves in the runners, collectors, crossover, mufflers and tail pipes, block modes, listening position.
// Units are SI. One instance is one engine; ess_render is called from one thread.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>
#if defined(VF_EMBEDDED_SOUND)
#define API extern "C"
#elif defined(_WIN32)
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif

namespace {
constexpr double SR = 48000, PI = 3.14159265358979, R = 287., P0 = 101325.;
constexpr int OS = 2;
constexpr double DT = 1. / (SR * OS);
constexpr int MAXCYL = 16, MODES = 8, SRC = 4;

struct Rng {
    uint32_t s = 2463534242u;
    double u() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s * 2.3283064e-10; }
    double n() { return (u() + u() + u() + u() - 2.) * 1.732; }
};
struct Lp {                                  // one-pole low pass
    double y = 0, a = 1;
    void set(double hz, double sr) { a = 1 - std::exp(-2 * PI * std::min(hz, sr * .45) / sr); }
    double operator()(double x) { return y += a * (x - y); }
};
struct Mode {                                // resonator: impulse response is a decaying sine of unit start amplitude
    double c = 0, r = 0, g = 0, y1 = 0, y2 = 0;
    void set(double hz, double q, double gain, double sr) {
        double w = 2 * PI * std::min(hz, sr * .45) / sr;
        r = std::exp(-w / (2 * q)); c = 2 * r * std::cos(w); g = gain * std::sin(w);
    }
    double operator()(double x) { double y = c * y1 - r * r * y2 + g * x; y2 = y1; return y1 = y; }
};
// compressible orifice flow, tabulated: phi(pr) = mdot * sqrt(R T) / (A p_up)
struct Phi {
    double t[1026];
    Phi() {
        const double g = 1.36;
        for (int i = 0; i < 1026; i++) {
            double pr = std::max(i / 1024., std::pow(2 / (g + 1), g / (g - 1)));
            pr = std::min(pr, 1.);
            t[i] = std::sqrt(std::max(0., 2 * g / (g - 1) * (std::pow(pr, 2 / g) - std::pow(pr, (g + 1) / g))));
        }
    }
    double operator()(double pr) const {
        if (pr >= 1) return 0;
        if (pr > .995) return t[1019] * std::sqrt(std::max(0., (1 - pr) / .0048828));    // finite slope near zero flow is kept by the solver
        double x = std::max(pr, 0.) * 1024; int i = (int)x; return t[i] + (t[i + 1] - t[i]) * (x - i);
    }
} phi;
inline double orifice(double A, double pa, double Ta, double pb, double Tb) {   // kg/s from a to b
    if (pa >= pb) return A * pa / std::sqrt(R * Ta) * phi(pb / pa);
    return -A * pb / std::sqrt(R * Tb) * phi(pa / pb);
}
struct Pipe {                                // two travelling waves, amplitude-dependent speed, wall losses
    static constexpr int N = 4096;
    std::vector<float> f, b; int w = 0; double d = 10, steep = 0, gain = 1, turb = 0, of = 0, ob = 0; Lp lf, lb;
    Pipe() : f(N, 0.f), b(N, 0.f) {}
    void set(double len, double c, double loss_db, double hz) {
        d = std::clamp(len / c / DT, 2., N - 8.); gain = std::pow(10., -loss_db / 20); lf.set(hz, SR * OS); lb.set(hz, SR * OS);
    }
    static double at(const std::vector<float>& v, int w, double d) {
        int i = (int)d; double q = d - i; return v[(w - i) & (N - 1)] * (1 - q) + v[(w - i - 1) & (N - 1)] * q;
    }
    void read() {                            // of: wave arriving at the far end, ob: wave arriving at the near end
        double kf = 1 - std::clamp(steep * of / P0, -.12, .12), kb = 1 - std::clamp(steep * ob / P0, -.12, .12);
        of = lf(at(f, w, std::max(1., d * kf))); ob = lb(at(b, w, std::max(1., d * kb)));
        // strong waves lose more: shocks and turbulence, so a resonance cannot grow without limit
        of *= gain / (1 + turb * std::fabs(of) / P0); ob *= gain / (1 + turb * std::fabs(ob) / P0);
    }
    static float safe(double x) { return (float)std::clamp(x, -2.5 * P0, 2.5 * P0); }       // far beyond any real wave, stops a runaway
    void write(double nearIn, double farIn) { w = (w + 1) & (N - 1); f[w] = safe(nearIn); b[w] = safe(farIn); }
};
// The pipes carry Riemann variables, not pressure: x = 7 P0 ((p / P0)^(1/7) - 1). For small waves x is the acoustic
// pressure, for deep vacuum behind a closed throttle p stays positive and mass is kept.
inline double pressure(double x) { double t = std::max(.3, 1 + x / (7 * P0)), q = t * t * t; return P0 * q * q * t; }
inline double riemann_exact(double p) { return 7 * P0 * (std::pow(p / P0, 1. / 7) - 1); }
struct Rie { double t[4098]; Rie() { for (int i = 0; i < 4098; i++) t[i] = riemann_exact(std::max(i, 1) / 512. * P0); } } rie;
inline double riemann(double p) {            // table from 0.1 to 8 bar, the rest is rare
    double x = p / P0 * 512; if (x < 50 || x >= 4096) return riemann_exact(p); int i = (int)x; return rie.t[i] + (rie.t[i + 1] - rie.t[i]) * (x - i);
}
// state x at a pipe end fed through an orifice from a volume; the answer lies between "no flow" and the source pressure
inline double port(double A, double ps, double Ts, double arriving, double Z, double Tp, double& mdot) {
    double xn = 2 * arriving; mdot = 0;
    if (A < 1e-9) return xn;
    auto g = [&](double x) { double p = pressure(x); mdot = orifice(A, ps, Ts, p, Tp); return x - xn - Z * mdot * R * (mdot > 0 ? Ts : Tp) / p; };      // gas from the cylinder brings its own temperature
    double a = xn, b = riemann(ps), fa = g(a), fb = g(b);
    if (fa * fb >= 0) { g(a); return a; }
    double x = a;
    for (int i = 0; i < 6; i++) {
        if (std::fabs(b - a) < 1. || fa == fb) break;
        x = (a * fb - b * fa) / (fb - fa);
        if (i & 1) x = .5 * (x + .5 * (a + b));
        double fx = g(x);
        if (fx * fa > 0) { a = x; fa = fx; } else { b = x; fb = fx; }
    }
    return x;
}
// The throttle never closes. Wide open it drops almost no pressure and the flow follows from a quadratic; nearly shut it is
// solved by secant steps from the last answer. The flow is always taken from the pipe side, so it can never be lost.
inline double throttle(double A, double ps, double Ts, double arriving, double Z, double Tp, double& mdot, double last) {
    double xn = 2 * arriving, xs = riemann(ps), D = xs - xn, K = Z * A * std::sqrt(2 * R * Ts / ps);
    double r = .5 * (std::sqrt(K * K + 4 * std::fabs(D)) - K), x = D > 0 ? xs - r * r : xs + r * r;
    auto pipe = [&](double x) { mdot = (x - xn) * pressure(x) / (Z * R * (x > xn ? Ts : Tp)); return x; };
    if (r * r < .06 * ps) return pipe(x);
    double lo = std::min(xn, xs), hi = std::max(xn, xs);
    auto g = [&](double x) { double p = pressure(x), m = orifice(A, ps, Ts, p, Tp); return x - xn - Z * m * R * (m > 0 ? Ts : Tp) / p; };
    double a = std::clamp(last, lo, hi), fa = g(a); if (std::fabs(fa) < 2.) return pipe(a);
    double b = std::clamp(a - .5 * fa, lo, hi); if (b == a) b = .5 * (lo + hi);
    double fb = g(b); if (fa == fb) return pipe(b);
    x = std::clamp(b - fb * (b - a) / (fb - fa), lo, hi); double fx = g(x);
    if (std::fabs(fx) > 20. && fx != fb) x = std::clamp(x - fx * (x - b) / (fx - fb), lo, hi);
    return pipe(x);
}
}

struct Params {                              // mirrored by ctypes in ess/physical.py, keep the order
    double cylinders, bore, stroke, rod, compression;
    double fire_deg[MAXCYL], bank[MAXCYL];
    double ivo, ivc, evo, evc, lift_in, lift_ex, d_in, d_ex, valves_in, valves_ex;
    double runner_len, runner_d, throttle_d, plenum_v, snorkel_len, snorkel_d, idle_area;
    double header_len, header_spread, header_d, mid_len, mid_d, cross, pipe_len, muf_len, muf_ratio, muf_absorb_db, muf_hz, tail_len, tail_d;
    double t_header_idle, t_header_load, t_tail_idle, t_tail_load, steepness, wave_loss, wall_db, wall_hz;
    double burn_deg, spark_deg, burn_eff, cov_idle, cov_load, overrun_cut_rpm, cyl_spread, inertia;
    double noise_port, noise_tail, noise_intake;
    double valve_tick, slap, combustion_block, injector, chain, chain_order, rolling;
    double mode_hz[MODES], mode_q[MODES], mode_gain[MODES];
    double starter_whine, starter_teeth;
    double gain_tail, gain_intake, gain_block, gain_all, compress, overrun_db, presence, rise_db;
    double cab_tail, cab_intake, cab_block, cab_struct, cab_tail_hz, cab_intake_hz, cab_block_hz, cab_reverb;
    double turbo, turbo_lag, turbo_hz, turbine_db, turbine_hz, whoosh, whistle, dump;
    double tail_x, tail_y, intake_y, engine_y, bank_diff, overrun_even, pops, red;
};
struct Input {                               // per block
    double rpm0, rpm1, throttle, fuel, spark, starter;
    double interior;                         // 0 outside, 1 cabin
    double lx, ly, lz, yaw;                  // listener, metres from the middle of the car, x right, y forward; yaw 0 looks forward
    double hit;                              // driveline take-up after a shift, 0..1
    double ground, wall, wall_gain, reverb;  // reflections: ground 0..1, distance to side walls (0: none)
};

struct Cylinder { double m = 0, T = 400, fresh = 0, back = 0, air = 0, xm = 0, burned = 0, q = 0, trapped = 0, last = 0, V = 0, xt = 0, mdot_e = 0, mdot_i = 0, p = P0; };

struct Engine {
    Params p; int n; Rng rng;
    double th = 0, ripple = 0, tbar = 0, load = 0, heat = 0, boost = 0, thr = 0, gap = 0, grit = 0, film = 0, ogain = 1, pull2 = 0, popA[2] = {0, 0}, popT[2] = {9, 9}, popL[2] = {.001, .001}, Ap, Vd, Vc, crank_r;
    Cylinder c[MAXCYL]; Pipe ex[MAXCYL], in[MAXCYL], mid[2], post[2], muf[2], tail[2], snk[2]; double plen[2] = {P0, P0};
    double zex, zin, u0[2]{}, s0[2]{}, U[2]{}, noise_lp[2]{}; Lp openL[2], openS[2], muflp[2], nport, ntail, nin, dc[4];
    Mode modes[MODES], cab[5][2], clunk[2]; double whine = 0, chainph = 0, tb = 0, block_prev = 0, valveE = 0;
    double hist[SRC][12]{}; int hp = 0; unsigned turn = 0;
    std::vector<float> line[SRC]; int lw = 0; static constexpr int LN = 8192;
    double pos[SRC][3] = {{-.55, -2.4, .3}, {.55, -2.4, .3}, {0, 1.9, .7}, {0, 1.35, .55}}; Mode spool[2], vent[2]; double dumpE = 0;
    double del[SRC][2][6]{}; bool placed = false; Lp dir[SRC][2][6], air[2]; double env = 0; Lp cf[4][2], cs[2], pr[2];
    std::vector<float> fdn[4]; int fl[4] = {1493, 1867, 2221, 2647}, fw = 0; Lp fd[4]; double xf = 0; bool first = true;
    double meter[9]{}, cyl0[6]{}; std::vector<float> trace; double dbg[1]{}, knock = 0, over = 0; double torque = 0;

    explicit Engine(const Params& q) : p(q) {
        for (auto& l : line) l.assign(LN, 0.f); for (auto& l : fdn) l.assign(4096, 0.f);
        configure(q); env = .04;
        for (int i = 0; i < MAXCYL; i++) { double a = phase(i), V = a < p.evo || a > p.ivc ? volume(180) : volume(a); c[i].T = 330; c[i].m = P0 * V / (R * 330);     // closed cylinders hold a full charge at rest
            c[i].last = a; c[i].air = p.runner_len * PI * p.runner_d * p.runner_d / 4 * P0 / (R * 315); }
    }
    void reset() { *this = Engine(Params(p)); }     // a new engine with the same parameters, so no filter, delay or counter can be forgotten
    void configure(const Params& q) { for (auto& k : c) k.V = 0;        // live parameter change: no clicks because only delays, gains and filters move
        p = q; n = (int)p.cylinders; crank_r = p.stroke / 2; Ap = PI * p.bore * p.bore / 4; Vd = Ap * p.stroke; Vc = Vd / (p.compression - 1);
        pos[0][0] = -p.tail_x; pos[1][0] = p.tail_x; pos[0][1] = pos[1][1] = p.tail_y; pos[2][1] = p.intake_y; pos[3][1] = p.engine_y;
        vent[0].set(1900, 2.2, 1, SR * OS); vent[1].set(3400, 2.5, .7, SR * OS);
        clunk[0].set(68, 3, 1, SR * OS); clunk[1].set(145, 5, .5, SR * OS);
        const double cab_hz[5] = {47, 78, 121, 176, 262};
        for (int i = 0; i < MODES; i++) modes[i].set(p.mode_hz[i], p.mode_q[i], p.mode_gain[i], SR * OS);
        for (int i = 0; i < 5; i++) for (int s = 0; s < 2; s++) cab[i][s].set(cab_hz[i] * (1 + .03 * s), 4.5, .22, SR);
        for (int b = 0; b < 2; b++) { openL[b].set(343 / (PI * p.tail_d) * .9, SR * OS); openS[b].set(343 / (PI * p.snorkel_d) * .9, SR * OS); muflp[b].set(p.muf_hz, SR * OS);
            cf[0][b].set(p.cab_tail_hz, SR); cf[1][b].set(p.cab_intake_hz, SR); cf[2][b].set(p.cab_block_hz, SR); cf[3][b].set(p.cab_tail_hz * 1.4, SR); cs[b].set(p.cab_tail_hz, SR); }
        nport.set(5200, SR * OS); ntail.set(3800, SR * OS); nin.set(2600, SR * OS); for (auto& d : dc) d.set(32, SR); air[0].set(16000, SR); air[1].set(16000, SR);
        for (auto& d : fd) d.set(3200, SR); pr[0].set(1100, SR); pr[1].set(1100, SR);
        temperatures();
    }
    void temperatures() {
        double Th = p.t_header_idle + (p.t_header_load - p.t_header_idle) * heat, Tt = p.t_tail_idle + (p.t_tail_load - p.t_tail_idle) * heat;
        double ch = std::sqrt(1.35 * R * Th), ct = std::sqrt(1.36 * R * Tt), cm = .5 * (ch + ct);
        double ah = PI * p.header_d * p.header_d / 4, ai = PI * p.runner_d * p.runner_d / 4;
        zex = P0 / (R * Th) * ch / ah; zin = P0 / (R * 310) * 353 / ai;
        for (int i = 0; i < n; i++) {
            double k = 1 + p.header_spread * (((i * 7) % n) / (double)std::max(1, n - 1) - .5);
            ex[i].set(p.header_len * k, ch, p.wall_db * p.header_len, p.wall_hz); ex[i].steep = p.steepness; ex[i].turb = p.wave_loss;
            in[i].set(p.runner_len, 353, .25, 14000); in[i].steep = p.steepness * .4;
        }
        for (int b = 0; b < 2; b++) {
            double k = b ? 1 + p.bank_diff : 1.;       // real pipes are never a perfect mirror pair
            mid[b].set(p.mid_len * k, cm, p.wall_db * p.mid_len + p.turbine_db, p.turbo > 0 ? std::min(p.wall_hz * .8, p.turbine_hz) : p.wall_hz * .8);     // a turbine wheel takes the edge off the pulses
            mid[b].steep = p.steepness; mid[b].turb = p.wave_loss;
            post[b].set(p.pipe_len * k, ct, p.wall_db * p.pipe_len, p.wall_hz * .7); post[b].steep = p.steepness * .7; post[b].turb = p.wave_loss;
            muf[b].set(p.muf_len * k, ct, p.muf_absorb_db, p.muf_hz * 1.6); tail[b].set(p.tail_len * k, ct, .3, 12000); snk[b].set(p.snorkel_len * k, 345, .3, 12000);
        }
    }
    double phase(int i) const { double a = th - p.fire_deg[i]; return a < 0 ? a + 720 : a >= 720 ? a - 720 : a; }
    double volume(double deg) const {
        double a = deg * PI / 180, s = std::sin(a); return Vc + Ap * (crank_r + p.rod - crank_r * std::cos(a) - std::sqrt(p.rod * p.rod - crank_r * crank_r * s * s));
    }
    static double lift(double a, double open, double close) {
        double x = (a - open) / (close - open); if (x <= 0 || x >= 1) return 0; double s = std::sin(PI * x); return s * s * (1.6 - .6 * s * s);
    }

    double pop(int b) {          // one crack: a steep front with a short tail
        if (popT[b] >= 6 * popL[b]) return 0;
        double x = popT[b] / popL[b]; popT[b] += DT; return popA[b] * x * std::exp(1.6 - 1.6 * x);
    }
    void sub(const Input& in_, double rpm, double* out) {
        // crank: imposed mean speed plus the ripple the gas torque itself makes (large while cranking, small at speed)
        double w = rpm * PI / 30, wi = std::max(1., w + ripple), dth = wi * DT * 180 / PI;
        th += dth; if (th >= 720) th -= 720;
        double A_thr = PI * p.throttle_d * p.throttle_d / 4, t3 = thr * thr * thr;
        // drive by wire: the pedal asks for torque, so the plates open with speed; the last part of the travel opens them fully
        double open = std::min(1., .30 * thr * rpm / p.red + t3 * t3); gap += (open - gap) * DT / .03;     // the plates are moved by a motor
        // the ECU lets in more air with rising speed on a closed throttle, the runner never sees a hard vacuum
        double shut = std::min(.2, p.idle_area * std::max(1., rpm / 1000)), at = A_thr * (shut + (1 - shut) * gap) * .82;
        double Th = p.t_header_idle + (p.t_header_load - p.t_header_idle) * heat;
        double tq = 0, blockx = 0, mdot_plen[2] = {0, 0}, colsum[2] = {0, 0}, hot = 0;
        double cd_i = p.valves_in * PI * p.d_in * p.lift_in * .62, cd_e = p.valves_ex * PI * p.d_ex * p.lift_ex * .66;
        const double cv = 760., cp = cv + R, amb = P0 * (1 + boost);
        for (int i = 0; i < n; i++) {
            Cylinder& k = c[i]; double a = phase(i), V = k.V > 0 ? k.V : volume(a), V2 = volume(a + dth), dV = V2 - V; k.V = V2;
            int b = (int)p.bank[i];
            ex[i].read(); in[i].read();
            double pc = k.m * R * k.T / V, me = 0, mi = 0;
            double le = lift(a, p.evo, p.evc), li = lift(a, p.ivo, p.ivc);
            // exhaust port
            double pe = port(cd_e * le, pc, k.T, ex[i].ob, zex, Th, me);
            double jet = me * (me > 0 ? k.T : .4 * Th) / 1200, turb = std::clamp(p.noise_port * jet * jet * nport(rng.n()) * 5e6,      // noise follows the speed of the gas, not its mass
                                     -.12 * P0, .12 * P0);
            // intake port
            double pi_ = port(cd_i * li, pc, k.T, in[i].of, zin, 315, mi);     // mi > 0: out of the cylinder into the runner
            ex[i].write(pe - ex[i].ob + turb, 0);                            // far end is written by the collector below
            // throttle end of the runner
            double mt; double pr = k.xt = throttle(at, plen[b], 312, in[i].ob, zin, 312, mt, k.xt);
            double inoise = std::clamp(p.noise_intake * mt * mt * nin(rng.n()) * 1e7, -.05 * P0, .05 * P0);
            // Linear waves do not keep the mass of a strongly pumped runner, so the true mass is counted and the mean follows it.
            k.air = std::max(0., k.air + mt * DT);
            double vr = p.runner_len * PI * p.runner_d * p.runner_d / 4, aim = riemann(std::clamp((k.air + k.back) * R * 315 / vr, .05 * P0, 3 * P0));
            k.xm += (.5 * (pi_ + pr) - k.xm) * DT / .02; double fix = std::clamp((aim - k.xm) * DT / .008, -400., 400.);
            in[i].write(pr - in[i].ob + inoise + fix, pi_ - in[i].of + fix);
            mdot_plen[b] -= mt; dbg[0] += mt;
            // burn
            auto since = [&](double at) { double y = at + p.spark_deg; return y >= 720 ? y - 720 : y; };      // degrees after the spark, 0 to 720
            double dur = p.burn_deg * (1.35 - .35 * std::min(1., load * 1.6)), x = since(a);
            if (x < since(k.last)) {            // the count started again: spark, how much of the charge burns in this cycle
                double cov = p.cov_idle + (p.cov_load - p.cov_idle) * std::min(1., load * 2);
                k.trapped = k.fresh; double f = k.fresh / std::max(k.m, 1e-9);
                bool cut = in_.fuel < .5 || rng.u() > in_.spark;
                double q = k.fresh / 14.7 * 43.5e6 * p.burn_eff * std::clamp(1.25 * (f - .18) / .6, .25, 1.);
                k.q = cut ? 0 : q * std::max(0., 1 + cov * rng.n()) * (1 + p.cyl_spread * std::sin(i * 2.4 + 1));
                k.burned = 0; k.fresh = 0;
                blockx += p.injector * .02 * (in_.fuel > .5);
            }
            double Q = 0;
            if (k.q > 0 && x >= 0 && x < dur) { double y = x / dur, f = 1 - std::exp(-5 * y * y * y); Q = k.q * std::max(0., f - k.burned); k.burned = f; } else if (x >= dur && x < 200) k.q = 0;
            double Tw = 420, hA = (250 + 1.1 * rpm * .05) * (2 * Ap + PI * p.bore * V / Ap) * (pc > 3 * P0 ? 3.2 : 1.);
            double dm = -(me + mi) * DT, H = 0;
            H -= me * cp * (me > 0 ? k.T : Th) * DT; H -= mi * cp * (mi > 0 ? k.T : 315) * DT;
            double f0 = k.fresh / std::max(k.m, 1e-9);
            // exhaust gas pushed back into the runner during overlap is breathed in again before any fresh air
            if (mi > 0) { k.back += mi * DT * (1 - f0); k.fresh -= mi * DT * f0; } else { double g = -mi * DT, r = std::min(g, k.back); k.back -= r; r = std::min(g - r, k.air); k.air -= r; k.fresh += r; }
            if (me > 0) k.fresh -= me * DT * f0; k.fresh = std::clamp(k.fresh, 0., k.m);
            double m2 = std::max(k.m + dm, 1e-7), E = k.m * cv * k.T + Q - pc * dV - hA * (k.T - Tw) * DT + H;
            k.T = std::clamp(E / (m2 * cv), 200., 3300.); k.m = m2; k.p = m2 * R * k.T / V2;
            tq += (k.p - P0) * dV / (dth * PI / 180);
            // block excitation: pressure rise, valve seats, piston slap
            double dp = (k.p - pc) / P0; if (a < 60 || a > 660) blockx += p.combustion_block * dp * .02;
            double sq = std::sqrt(rpm / 1000);
            if (k.last < p.ivc && a >= p.ivc) blockx += p.valve_tick * sq * (.8 + .4 * rng.u()) * .05; if (k.last < p.evc && a >= p.evc) blockx += p.valve_tick * sq * (.7 + .4 * rng.u()) * .04;
            if (k.last > 700 && a < 20) blockx += p.slap * std::min(3., k.p / P0 / 20) * .05;
            if (!i) { cyl0[0] = a; cyl0[1] = k.p / P0; cyl0[2] = me; cyl0[3] = -mi; cyl0[4] = pressure(pe) / P0; cyl0[5] = pressure(pi_) / P0; }
            k.last = a; colsum[b] += ex[i].of; hot += me > 0 ? me : 0;
        }
        // ripple of the crank speed
        double J = p.inertia; tbar += (tq - tbar) * DT * 2 * PI * 6; ripple += ((tq - tbar) / J - ripple * 45) * DT; ripple = std::clamp(ripple, -w * .35, w * .35); torque += (tq - torque) * DT * 8;
        // collectors: all pipes meet at one pressure
        double ah = p.header_d * p.header_d, am = p.mid_d * p.mid_d; int nb[2] = {0, 0}; for (int i = 0; i < n; i++) nb[(int)p.bank[i]]++;
        int banks = nb[1] ? 2 : 1; double pj[2];
        for (int b = 0; b < banks; b++) { mid[b].read(); post[b].read(); muf[b].read(); tail[b].read(); snk[b].read(); pj[b] = 2 * (ah * colsum[b] + am * mid[b].ob) / (nb[b] * ah + am); }
        for (int i = 0; i < n; i++) { int b = (int)p.bank[i]; ex[i].b[ex[i].w] = (float)(pj[b] - ex[i].of); }
        // afterfire: a pull leaves unburnt fuel on the pipe walls, it goes off in single cracks when the throttle shuts or the spark is held back
        if (p.pops > 0) {
            double cutting = in_.fuel < .5 ? 1. : in_.spark < .5 ? 2.2 : 0., high = std::clamp((rpm / p.red - .38) / .35, 0., 1.);
            film += ((cutting > 0 ? 0. : std::clamp((load - .45) / .4, 0., 1.) * high) - film) * DT / (cutting > 0 ? .55 : .9);
            if (cutting > 0 && film > .08 && rng.u() < 34 * p.pops * cutting * film * high * DT) {
                int b = banks > 1 && rng.u() < .5; double e = -std::log(std::max(1e-4, rng.u()));      // many small ones, few loud ones
                popA[b] = std::min(1.25, .3 + .42 * e) * std::sqrt(pull2) * std::min(1.2, .5 + .5 * p.pops) / std::clamp(ogain, .12, 1.); popL[b] = .0007 + .0013 * rng.u(); popT[b] = 0; film *= .95;
            }
        }
        // crossover between the banks
        double m0 = mid[0].of, m1 = banks > 1 ? mid[1].of : 0, q0 = post[0].ob, q1 = banks > 1 ? post[1].ob : 0, pX = .5 * (m0 + m1 + q0 + q1), x = banks > 1 ? p.cross : 0;
        for (int b = 0; b < banks; b++) {
            double m = b ? m1 : m0, q = b ? q1 : q0, ps = (1 - x) * (m + q) + x * pX;
            mid[b].write(pj[b] - mid[b].ob, ps - m);
            // muffler: a wide lossy chamber between the pipe and the tail
            double a2 = am * p.muf_ratio, a3 = p.tail_d * p.tail_d * 2;
            double p1 = 2 * (am * post[b].of + a2 * muf[b].ob) / (am + a2), p2 = 2 * (a2 * muf[b].of + a3 * tail[b].ob) / (a2 + a3);
            post[b].write(ps - q, p1 - post[b].of);
            muf[b].write(muflp[b](p1 - muf[b].ob), p2 - muf[b].of);
            // open end: low frequencies are reflected, high ones leave
            double ar = tail[b].of, refl = -.96 * openL[b](ar), rho = P0 / (R * (p.t_tail_idle + (p.t_tail_load - p.t_tail_idle) * heat)), ct = std::sqrt(1.36 * P0 / rho);
            double go = p2 - tail[b].ob; if (load > .45 && in_.fuel > .5) pull2 += (go * go - pull2) * DT / .15;      // how strong the pulses are while it pulls
            tail[b].write(go + pop(b), refl);
            double area = PI * a3 / 4, u = (ar - refl) / (rho * ct), vol = u * area, Un = vol - u0[b]; u0[b] = vol;
            double jet = p.noise_tail * std::min(4., u * u / 2500.) * ntail(rng.n());
            out[b] += (1.2 / (4 * PI) * Un / DT + jet) * p.gain_tail;
            // plenum and snorkel
            double rs = snk[b].ob, zs = 1.2 * 343 / (PI * p.snorkel_d * p.snorkel_d / 4), pl = plen[b] - amb; double us = (pl - 2 * rs) / zs;
            plen[b] += (mdot_plen[b] - us * 1.2) * DT * 1.4 * R * 310 / p.plenum_v; plen[b] = std::clamp(plen[b], .2 * P0, 4 * P0);
            double sr = snk[b].of, srf = -.95 * openS[b](sr); snk[b].write(rs + zs * us, srf);
            double vs = (sr - srf) / (1.2 * 343) * PI * p.snorkel_d * p.snorkel_d / 4, dvs = vs - s0[b]; s0[b] = vs; out[2] += 1.2 / (4 * PI) * dvs / DT * p.gain_intake;
        }
        // block: modes hit by the events above, chain and gears, starter
        double rr = rpm / 1000; blockx += p.rolling * rr * rr * rng.n() * 4e-5; double bs = 0; for (auto& m : modes) bs += m(blockx); bs += clunk[0](knock) + clunk[1](knock); knock = 0;
        chainph += wi * p.chain_order * DT; if (chainph > 2 * PI * 1e3) chainph -= 2 * PI * 1e3; bs += p.chain * rr * (std::sin(chainph) + .4 * std::sin(2 * chainph + 1)) * 2e-3;
        if (in_.starter > 0) { whine += wi * p.starter_teeth * DT; if (whine > 200 * PI * 1e2) whine -= 200 * PI * 1e2;
// Measured on five recorded cold starts of one engine: two gear series (about 240 and 302 Hz with octaves), rough, not a clean tone,
            // bending with every compression, 12 dB or more below the idle
            double pull = .55 + .45 * std::clamp(-tq / 120, -1., 1.), q = rng.n(); grit += (q - grit) * .22;
            double g1 = whine * .5, g2 = whine * .63;
            bs += in_.starter * p.starter_whine * (.55 * std::sin(g1) + .75 * std::sin(2 * g1 + 1) + .5 * std::sin(g2 + 2) + .55 * std::sin(2 * g2) + .3 * std::sin(4 * g1 + .7) + .28 * std::sin(4 * g2 + 1.9) + .16 * std::sin(8 * g2) + 2.6 * grit) * pull * .055; }
        if (p.turbo > 0) { double aim = p.turbo * thr * std::clamp((rpm - 900) / 1700, 0., 1.) * (1 - .35 * std::clamp(rpm / p.red / .35 - 1.7, 0., 1.)); boost += (aim - boost) * DT / std::max(.02, p.turbo_lag); double tn = std::clamp(boost / p.turbo, 0., 1.2);
            double fz = p.turbo_hz * (.28 + .72 * tn); tb += 2 * PI * fz * DT; if (tb > 2 * PI * 1e3) tb -= 2 * PI * 1e3;
            // two compressor wheels never turn exactly alike, so the whistle beats a little; the rush of air follows the flow
            if (turn++ % 64 == 0) { spool[0].set(fz * .45, 2.5, 1, SR * OS); spool[1].set(fz * .8, 5, .6, SR * OS); }
            double air = tn * tn * std::min(1., rpm / 5000), z = rng.n();
            out[2] += (p.whistle * (std::sin(tb) + .7 * std::sin(tb * 1.0131 + .5)) * tn * tn * .08 + p.whoosh * (spool[0](z) + spool[1](z)) * air * .3) * p.gain_intake;
            // closed throttle with pressure in the pipes: the recirculation valves let it go
            if (aim < boost * .4 && boost > .25 * p.turbo) dumpE = std::max(dumpE, boost / p.turbo); dumpE *= 1 - DT / .16;
            if (dumpE > 1e-3) out[2] += p.dump * dumpE * (vent[0](z) + vent[1](z)) * .35 * p.gain_intake; }
        out[3] += bs * p.gain_block;
        (void)hot;
    }

    static double wrap_line(const std::vector<float>& l, int w, double d) { int i = (int)d; double q = d - i; return l[(w - i) & (LN - 1)] * (1 - q) + l[(w - i - 1) & (LN - 1)] * q; }

    void outside(const Input& in_, double* L, bool update) {
        const int paths = in_.wall > 0 ? 5 : 2; L[0] = L[1] = 0;
        for (int s = 0; s < SRC; s++) for (int e = 0; e < 2; e++) for (int q = 0; q < paths; q++) {
            if (update) {                    // geometry once per block; delays glide, which also gives the Doppler shift
                double side = e ? .1 : -.1, cy = std::cos(in_.yaw), sy = std::sin(in_.yaw);
                double ex_ = in_.lx + side * cy, ey = in_.ly + side * sy, x = pos[s][0], y = pos[s][1], z = pos[s][2];
                if (q == 1) z = -z; if (q == 2) x = -2 * in_.wall - x; if (q == 3) x = 2 * in_.wall - x; if (q == 4) y = -2 * (in_.wall + 6) - y;
                double dx = ex_ - x, dy = ey - y, dz = in_.lz - z, r = std::max(.6, std::sqrt(dx * dx + dy * dy + dz * dz));
                double ax = s < 2 ? -1 : (s == 2 ? 1 : 0), cosr = ax * dy / r * (q == 4 ? -1 : 1);      // tail pipes point back, the intake points forward
                double lit = s == 3 ? .8 : .42 + .58 * (.5 + .5 * cosr), hear = .5 + .5 * (((x - ex_) * cy + (y - ey) * sy) / r) * (e ? 1 : -1);
                double co = q == 0 ? 1 : q == 1 ? in_.ground * .75 : in_.wall_gain * .7;
                tgt[s][e][q] = r / 343 * SR; amp[s][e][q] = co * lit * (.72 + .28 * hear) / r;
                double hz = (s == 3 ? 7000 : 1500 + 14500 * std::pow(.5 + .5 * cosr, 1.5)) * (.55 + .45 * hear) / (1 + r / 60) * (q ? .6 : 1); dir[s][e][q].set(hz, SR);
                if (!placed) { del[s][e][q] = tgt[s][e][q]; ga[s][e][q] = amp[s][e][q]; }
            }
            double& d = del[s][e][q]; d += std::clamp((tgt[s][e][q] - d) * .0015, -.25, .25); double& g = ga[s][e][q]; g += (amp[s][e][q] - g) * .002;
            L[e] += dir[s][e][q](wrap_line(line[s], lw, std::clamp(d, 1., LN - 4.))) * g;
        }
        if (update) placed = true;
        if (in_.reverb > 0) {                // hard room: four feedback delays
            double v[4], sum = 0; for (int i = 0; i < 4; i++) { v[i] = fd[i](fdn[i][(fw - fl[i]) & 4095]); sum += v[i]; }
            for (int i = 0; i < 4; i++) fdn[i][fw & 4095] = (float)((i & 1 ? L[1] : L[0]) * .5 + (v[i] - .5 * sum) * .82); fw++;
            L[0] += in_.reverb * (v[0] + v[2]) * .6; L[1] += in_.reverb * (v[1] + v[3]) * .6;
        }
    }
    double tgt[SRC][2][6]{}, amp[SRC][2][6]{}, ga[SRC][2][6]{};

    void inside(const double* s, double* L) {
        for (int e = 0; e < 2; e++) {
            double tl = s[0] * (e ? .75 : 1) + s[1] * (e ? 1 : .75), a = cs[e](cf[0][e](tl)) * p.cab_tail, b = cf[1][e](s[2]) * p.cab_intake, k = cf[2][e](s[3]) * p.cab_block, st = cf[3][e](s[3] + .2 * tl) * p.cab_struct;
            double x = a + b + k + st, m = 0; for (int i = 0; i < 5; i++) m += cab[i][e](x); L[e] = x + m * p.cab_reverb;
        }
    }

    void render(const Input& q, int count, float* out, float* stems) {
        // slow states: load, heat in the pipes
        double sec = count / SR, target = std::clamp(q.throttle, 0., 1.);
        trace.resize(count * 6); temperatures(); double peak[SRC]{}; if (q.hit > 0) knock = q.hit * .9;
        for (int i = 0; i < count; i++) {
            double k = (i + .5) / count, rpm = std::max(20., q.rpm0 + (q.rpm1 - q.rpm0) * k), s[SRC]{};
            thr += (target - thr) * (1 - std::exp(-1 / (SR * .018)));
            // empirical, not physics: cold resonances of the simple pipe model make unburned strokes too loud, one gain corrects overrun (all) and ignition cut (half)
            { double shut = std::clamp((rpm - 1300) / 900, 0., 1.) * std::clamp((.06 - target) / .04, 0., 1.);       // closed throttle well above idle
              double aim = q.starter > 0 ? 0. : std::max(q.fuel < .5 ? 1. : q.spark < .5 ? .5 : 0., shut); over += (aim - over) / (SR * .02); } double og = std::pow(10., (p.overrun_db + p.overrun_even * std::max(0., 1 - rpm / p.red)) * over / 20); ogain = og;
            for (int o = 0; o < OS; o++) { double t[SRC]{}; sub(q, rpm, t); hp = (hp + 1) % 12; for (int z = 0; z < SRC; z++) hist[z][hp] = t[z]; }
            for (int j = 0; j < 6; j++) trace[i * 6 + j] = (float)cyl0[j];
            static const double h[12] = {-.0043, -.0117, .0148, .0697, -.0312, .4627, .4627, -.0312, .0697, .0148, -.0117, -.0043};
            for (int z = 0; z < SRC; z++) { double y = 0; for (int j = 0; j < 12; j++) y += h[j] * hist[z][(hp + 12 - j) % 12]; s[z] = (y - dc[z](y)) * (z < 2 ? og : 1); if (z < 2) s[z] += p.presence * (s[z] - pr[z](s[z])); peak[z] += s[z] * s[z]; line[z][lw = z ? lw : (lw + 1) & (LN - 1)] = (float)s[z]; if (stems) stems[i * SRC + z] = (float)s[z]; }
            if (first) { xf = q.interior; } first = false; xf += std::clamp(q.interior - xf, -1 / (SR * .06), 1 / (SR * .06));
            double A[2]{}, B[2]{}; if (xf < 1) outside(q, A, i == 0); if (xf > 0) inside(s, B); else if (i == 0) {}
            for (int e = 0; e < 2; e++) A[e] = A[e] * (1 - xf) + B[e] * xf;
            // Idle and full load are about 36 dB apart, too much for one volume setting. Only the low speeds are lifted and the gain follows
            // the speed, not the signal, so nothing pumps and a gear change or a lift keeps its full step.
            double up = std::clamp((rpm - 900) / (.35 * p.red), 0., 1.), pull = std::clamp((load - .35) / .6, 0., 1.);
            double want = std::pow(10., -1.4 * (1 - up * up * (3 - 2 * up)) * (1 - .8 * pull));     // an engine that pulls is loud by itself
            env += (want - env) / (SR * (want > env ? .008 : .08));
            double g = p.gain_all * std::pow(env, p.compress - 1) * std::pow(10., p.rise_db * (std::max(rpm, 3000.) - p.red) / 20000);
            for (int e = 0; e < 2; e++) { double y = A[e] * g, a = std::fabs(y); if (a > .7) y = std::copysign(.7 + .244 * std::tanh((a - .7) / .244), y); out[i * 2 + e] = (float)y; }
        }
        dbg[0] /= count * OS; meter[7] = dbg[0]; meter[8] = boost; dbg[0] = 0; double fresh = 0; for (int i = 0; i < n; i++) fresh += c[i].trapped; fresh /= n * (P0 * (Vd + Vc) / (R * 320)); load += (std::clamp(fresh, 0., 4.) - load) * (1 - std::exp(-sec / .05));
        double hot = q.fuel > .5 ? std::clamp(load * std::min(1., q.rpm1 / 5000 + .25), 0., 1.) : 0; heat += (hot - heat) * (1 - std::exp(-sec / (hot > heat ? .9 : 2.5)));
        for (int z = 0; z < SRC; z++) meter[z] = std::sqrt(peak[z] / count); meter[4] = load; meter[5] = heat; meter[6] = torque;
    }
};

API void* ess_create(const Params* p, int size) { return size == (int)sizeof(Params) && p->cylinders >= 1 && p->cylinders <= MAXCYL ? new Engine(*p) : nullptr; }
API void ess_destroy(void* e) { delete (Engine*)e; }
API void ess_reset(void* e) { ((Engine*)e)->reset(); }
API void ess_warm(void* e, double heat, double load) { auto* g = (Engine*)e; g->heat = heat; g->load = load; g->temperatures(); }     // start from hot pipes
API void ess_configure(void* e, const Params* p) { ((Engine*)e)->configure(*p); }
API void ess_render(void* e, const Input* q, int n, float* out, float* stems) { ((Engine*)e)->render(*q, n, out, stems); }
API void ess_meters(void* e, double* m) { std::memcpy(m, ((Engine*)e)->meter, 72); }
API void ess_trace(void* e, float* t) { auto& v = ((Engine*)e)->trace; std::memcpy(t, v.data(), v.size() * 4); }      // cylinder 1: angle, pressure, exhaust and intake flow, port pressures
API int ess_sizes(int which) { return which ? (int)sizeof(Input) : (int)sizeof(Params); }

#if defined(VF_EMBEDDED_SOUND)
#include "live_voice.inl"
#endif
