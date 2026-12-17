// Insert modules. Each one processes a short control block in place.
#pragma once
#include "dsp.hpp"
#include "params.hpp"

namespace djyx {

struct Ctx {
    const Params& p;
    const float* v;    // live parameter values, modulation already applied
    double beat;       // song position at the start of the block
    double spb;        // samples per beat
    uint64_t frame;
    float operator()(int id) const { return v[id]; }
    bool on(int id) const { return v[id] > 0.5f; }
};

// Click-free bypass.
struct Bypass {
    float a = 0;
    bool idle(bool on) const { return !on && a < 1e-4f; }
    float next(bool on) { return a += 0.004f * ((on ? 1.f : 0.f) - a); }
};

struct Isolator {
    Bypass by;
    Svf s[2][10];
    Ramp gl, gm, gh;
    static float gain(const Ctx& c, int g, int k) {
        return c.on(k) || c(g) <= -59.5f ? 0.f : db2lin(c(g));
    }
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.iso;
        const bool on = c.on(p.on);
        if (by.idle(on)) return;
        constexpr float q = 0.70710678f;
        SvfCoef l1, h1, l2, h2;
        l1.set(Shape::LowPass, c(p.f1), q);
        h1.set(Shape::HighPass, c(p.f1), q);
        l2.set(Shape::LowPass, c(p.f2), q);
        h2.set(Shape::HighPass, c(p.f2), q);
        // Fourth-order Linkwitz-Riley sums to this allpass; the low band needs it to stay in phase.
        SvfCoef ap = l2;
        ap.m0 = 1; ap.m1 = -2.f / q; ap.m2 = 0;
        gl.to(gain(c, p.low, p.klow), n);
        gm.to(gain(c, p.mid, p.kmid), n);
        gh.to(gain(c, p.high, p.khigh), n);
        for (int i = 0; i < n; i++) {
            float a = by.next(on), g0 = gl.next(), g1 = gm.next(), g2 = gh.next();
            for (int ch = 0; ch < 2; ch++) {
                float& x = ch ? R[i] : L[i];
                auto& f = s[ch];
                float lo = f[0].run(ap, f[1].run(l1, f[2].run(l1, x)));
                float up = f[3].run(h1, f[4].run(h1, x));
                float mi = f[5].run(l2, f[6].run(l2, up));
                float hi = f[7].run(h2, f[8].run(h2, up));
                x = lerp(x, lo * g0 + mi * g1 + hi * g2, a);
            }
        }
    }
};

struct ParametricEq {
    struct Band { Bypass by; Svf f[2], det; Follower env; float dyn = 0; } b[kBands];
    bool heardNow(int want) const { return !ear.idle(want > 0); }
    Svf solo[2];
    Bypass ear;
    int heard = 0;
    void process(float* L, float* R, int n, const Ctx& c, int layer) {
        const auto& eq = c.p.eq[layer];
        const bool all = c.on(eq.on);
        const float att = pole(8), rel = pole(140);
        for (int k = 0; k < kBands; k++) {
            auto& s = b[k];
            const auto& p = eq.b[k];
            const bool on = all && c.on(p.on);
            if (s.by.idle(on)) { s.dyn = 0; continue; }
            const auto type = Shape(int(c(p.type)));
            const int ch = int(c(p.ch));
            const float range = c(p.range);
            const bool gained = type <= Shape::HighShelf;
            s.dyn = 0;
            if (gained && std::abs(range) > 0.05f) {
                SvfCoef d;
                d.set(Shape::BandPass, c(p.freq), std::clamp(c(p.q), 0.4f, 8.f));
                for (int i = 0; i < n; i++)
                    s.env.run(std::abs(s.det.run(d, 0.5f * (L[i] + R[i]))), att, rel);
                float over = std::clamp(lin2db(s.env.z) + 3.f - c(p.thr), 0.f, 24.f);
                s.dyn = std::copysign(std::min(over * 0.75f, std::abs(range)), range);
            }
            SvfCoef f;
            f.set(type, c(p.freq), c(p.q), c(p.gain) + s.dyn);
            for (int i = 0; i < n; i++) {
                float a = s.by.next(on), l = L[i], r = R[i];
                if (ch == 1 || ch == 2) {
                    float m = 0.5f * (l + r), d = 0.5f * (l - r);
                    float& x = ch == 1 ? m : d;
                    x = lerp(x, s.f[0].run(f, x), a);
                    L[i] = m + d;
                    R[i] = m - d;
                } else {
                    if (ch != 4) L[i] = lerp(l, s.f[0].run(f, l), a);
                    if (ch != 3) R[i] = lerp(r, s.f[1].run(f, r), a);
                }
            }
        }
        // Listen: only the region the chosen band works on.
        const int want = int(c(eq.listen));
        if (want) heard = want - 1;
        if (!heardNow(want)) return;
        SvfCoef f;
        f.set(Shape::BandPass, c(eq.b[heard].freq), std::clamp(c(eq.b[heard].q), 1.2f, 10.f));
        for (int i = 0; i < n; i++) {
            const float a = ear.next(want > 0);
            L[i] = lerp(L[i], solo[0].run(f, L[i]), a);
            R[i] = lerp(R[i], solo[1].run(f, R[i]), a);
        }
    }
};

// One-knob sweep: negative is low-pass, positive is high-pass.
struct SweepFilter {
    Bypass by;
    Svf s[2][2];
    Ramp amt;
    bool high = false;
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.filt;
        const bool on = c.on(p.on);
        if (by.idle(on)) return;
        const float pos = c(p.pos), mag = std::abs(pos);
        if (mag > 0.002f && amt.cur < 0.01f) high = pos > 0;
        const bool flip = mag > 0.002f && high != (pos > 0);  // fade out before changing sides
        amt.to(flip ? 0.f : std::min(1.f, mag / 0.04f), n);
        SvfCoef f;
        const float m = flip ? 0.f : mag;
        const bool steep = c(p.slope) > 0.5f;
        f.set(high ? Shape::HighPass : Shape::LowPass,
              high ? 20.f * std::pow(450.f, m) : 20000.f * std::pow(0.003f, m), c(p.res));
        SvfCoef g;
        g.set(high ? Shape::HighPass : Shape::LowPass,
              high ? 20.f * std::pow(450.f, m) : 20000.f * std::pow(0.003f, m), 0.6f);
        const float dr = db2lin(c(p.drive)), hot = std::min(1.f, c(p.drive) / 3.f), inv = 1.f / std::sqrt(dr);
        for (int i = 0; i < n; i++) {
            const float a = by.next(on) * amt.next();
            for (int ch = 0; ch < 2; ch++) {
                float& x = ch ? R[i] : L[i];
                float y = lerp(x, std::tanh(x * dr) * inv, hot);
                y = s[ch][0].run(f, y);
                const float y2 = s[ch][1].run(g, y);
                x = lerp(x, steep ? y2 : y, a);
            }
        }
    }
};

// Rolling memory of the programme: loop roll, reverse and vinyl brake. On release the
// output returns to the live position, so the track never drifts.
struct DeckBuffer {
    static constexpr uint32_t kSize = 1u << 21, kMask = kSize - 1;
    enum Mode { Live, Roll, Reverse, Brake };
    std::vector<float> b[2] = {std::vector<float>(kSize), std::vector<float>(kSize)};
    int64_t w = 0, valid = 0, start = 0;
    int mode = Live;
    double pos = 0, old = 0;
    float rate = 1, oldRate = 1, xf = 0;

    float read(int ch, double at) const {
        const auto i = int64_t(std::floor(at));
        const float t = float(at - double(i));
        auto g = [&](int64_t k) {
            return k > w || k < 0 ? 0.f : b[ch][uint32_t(k) & kMask];
        };
        if (t < 1e-6f) return g(i);
        const float a = g(i - 1), x = g(i), y = g(i + 1), d = g(i + 2);
        const float c1 = 0.5f * (y - a), c2 = a - 2.5f * x + 2 * y - 0.5f * d;
        const float c3 = 0.5f * (d - a) + 1.5f * (x - y);
        return ((c3 * t + c2) * t + c1) * t + x;
    }
    void jump() { old = pos; oldRate = rate; xf = 1; }

    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.deck;
        int want = Live;
        if (c.on(p.on))
            want = c.on(p.brake) ? Brake : c.on(p.rev) ? Reverse : c.on(p.roll) ? Roll : Live;
        const double div = kDiv[int(c(p.div))];
        const auto len = int64_t(std::clamp(div * c.spb, 64.0, double(kSize / 2 - 8)));
        if (want != mode) {
            jump();
            if (mode == Roll && w - start >= int64_t(kSize / 2)) valid = w;
            mode = want;
            start = w;
            rate = 1;
            if (mode == Roll && c.on(p.quant))
                start -= std::min<int64_t>(w - valid, int64_t(std::fmod(c.beat, div) * c.spb));
            pos = double(w);
        }
        const float slow = 1.f / (c(p.stop) * kRate);
        for (int i = 0; i < n; i++, w++) {
            // A long roll stops recording once its loop is safely captured.
            if (mode != Roll || w - start < int64_t(kSize / 2)) {
                b[0][uint32_t(w) & kMask] = L[i];
                b[1][uint32_t(w) & kMask] = R[i];
            }
            if (mode == Live && xf <= 0) { pos = double(w); continue; }
            double next = double(w);
            float amp = 1;
            if (mode == Roll) next = double(start + (w - start) % len);
            if (mode == Reverse) {
                next = pos - 1;
                if (next < double(valid) + 4 || double(w) - next > kSize - 64) next = double(w);
            }
            if (mode == Brake) {
                rate = std::max(0.f, rate - slow);
                next = pos + rate;
                amp = std::min(1.f, rate * 6);
            } else {
                rate = mode == Reverse ? -1.f : 1.f;
            }
            if (xf <= 0 && std::abs(next - pos) > 1.5) { old = pos + rate; oldRate = rate; xf = 1; }
            pos = next;
            float l = read(0, pos) * amp, r = read(1, pos) * amp;
            if (xf > 0) {
                l = lerp(l, read(0, old), xf);
                r = lerp(r, read(1, old), xf);
                old = std::min(old + oldRate, double(w));
                xf -= 1 / 144.f;
            }
            L[i] = l;
            R[i] = r;
        }
    }
};

struct Crusher {
    Bypass by;
    float hold[2] = {}, ph = 1;
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.crush;
        const bool on = c.on(p.on);
        if (by.idle(on)) return;
        const float q = std::exp2(c(p.bits) - 1), step = 1.f / c(p.down), d = db2lin(c(p.drive));
        const float inv = 1.f / std::sqrt(d), hot = std::min(1.f, c(p.drive) / 3.f), mix = c(p.mix);
        for (int i = 0; i < n; i++) {
            const float a = by.next(on) * mix;
            ph += step;
            const bool tick = ph >= 1;
            if (tick) ph -= 1;
            for (int ch = 0; ch < 2; ch++) {
                float& x = ch ? R[i] : L[i];
                if (tick) hold[ch] = std::round(lerp(x, std::tanh(x * d) * inv, hot) * q) / q;
                x = lerp(x, hold[ch], a);
            }
        }
    }
};

struct Modulation {
    Bypass by;
    Delay d[2] = {Delay(4096), Delay(4096)};
    float ap[2][6] = {}, fb[2] = {}, cur[2] = {200, 200};
    double ph = 0;
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.mod;
        const bool on = c.on(p.on);
        if (by.idle(on)) return;
        const int type = int(c(p.type));
        if (c.on(p.sync)) ph = std::fmod(c.beat / kDiv[int(c(p.rate))], 1.0);
        else ph = std::fmod(ph + c(p.hz) * n / kRate, 1.0);
        const float depth = c(p.depth), f = c(p.fb), mix = c(p.mix);
        float tgt[2], ac[2];
        for (int ch = 0; ch < 2; ch++) {
            const float l = std::sin(2 * kPi * float(ph + ch * 0.25));
            const float base = kRate / c(p.center);
            tgt[ch] = type == 2 ? kRate * 0.001f * (14 + 6 * depth * l)
                                : std::clamp(base * std::exp2(2.f * depth * l), 2.f, 3000.f);
            const float t = std::tan(kPi * std::clamp(c(p.center) * std::exp2(2 * depth * l), 30.f, 18000.f) / kRate);
            ac[ch] = (t - 1) / (t + 1);
        }
        for (int i = 0; i < n; i++) {
            const float a = by.next(on) * mix;
            for (int ch = 0; ch < 2; ch++) {
                float& x = ch ? R[i] : L[i];
                float y;
                cur[ch] += 0.01f * (tgt[ch] - cur[ch]);
                if (type == 1) {
                    y = x + std::tanh(fb[ch] * f);
                    for (float& z : ap[ch]) {
                        const float o = ac[ch] * y + z;
                        z = y - ac[ch] * o;
                        y = o;
                    }
                    d[ch].push(x);
                } else {
                    y = d[ch].read(cur[ch]);
                    d[ch].push(x + std::tanh(y * (type == 2 ? f * 0.3f : f)));
                }
                fb[ch] = y;
                x = lerp(x, y, a);
            }
        }
    }
};

struct StepGate {
    Bypass by;
    float g = 1, level = 1;
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.gate;
        const double step = kDiv[int(c(p.rate))];
        const double pos = std::max(0.0, c.beat / step);
        level = c(p.step[int64_t(pos) % kSteps]);
        const bool on = c.on(p.on);
        if (by.idle(on)) return;
        const float tgt = 1 - c(p.depth) * (1 - level), k = pole(c(p.smooth));
        for (int i = 0; i < n; i++) {
            g += k * (tgt - g);
            const float a = lerp(1, g, by.next(on));
            L[i] *= a;
            R[i] *= a;
        }
    }
};

// Tape-style echo. Bypassing it closes the send and lets the tail ring out.
struct Echo {
    Bypass by;
    Delay d[2] = {Delay(1u << 19), Delay(1u << 19)};
    OnePole hp[2], lp[2];
    Follower env;
    Ramp wet;
    float time = 18000;
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.echo;
        const bool on = c.on(p.on), frz = c.on(p.freeze);
        const float tgt = std::min(float(kDiv[int(c(p.div))] * c.spb), 500000.f);
        const float h = onePoleCoef(c(p.hp)), l = onePoleCoef(c(p.lp));
        const float fb = frz ? 1.f : c(p.fb), ping = c(p.ping), duck = c(p.duck) * 10;
        const float att = pole(5), rel = pole(220);
        wet.to(c(p.mix), n);
        if (std::abs(tgt - time) > 1) time += (tgt - time) * 0.0025f; else time = tgt;
        for (int i = 0; i < n; i++) {
            const float a = by.next(on && !frz), w = wet.next();
            float y[2] = {d[0].read(time), d[1].read(time)};
            float x[2] = {L[i] * a, R[i] * a};
            const float mono = 0.7f * (x[0] + x[1]);
            const float in[2] = {lerp(x[0], mono, ping), lerp(x[1], 0, ping)};
            const float back[2] = {lerp(y[0], y[1], ping), lerp(y[1], y[0], ping)};
            for (int ch = 0; ch < 2; ch++) {
                float r = back[ch] * fb;
                if (!frz) r = std::tanh(lp[ch].lp(hp[ch].hp(r, h), l));
                d[ch].push(in[ch] + r);
            }
            const float e = env.run(std::max(std::abs(L[i]), std::abs(R[i])), att, rel);
            const float g = w / (1 + duck * e);
            L[i] += y[0] * g;
            R[i] += y[1] * g;
        }
    }
};

// Eight-line feedback delay network with a Householder matrix.
struct Reverb {
    static constexpr int N = 8;
    static constexpr float kLen[N] = {1433, 1601, 1867, 2053, 2251, 2399, 2617, 2797};
    static constexpr int kDif[4] = {142, 379, 107, 277};
    Bypass by;
    Delay line[N], pre{16384}, dif[4] = {Delay(512), Delay(512), Delay(512), Delay(512)};
    OnePole damp[N], cut[2];
    Ramp wet;
    float size = 1, ph = 0;
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.verb;
        const bool on = c.on(p.on), frz = c.on(p.freeze);
        const float dk = onePoleCoef(c(p.damp)), lc = onePoleCoef(c(p.lowcut));
        const float pd = c(p.pre) * 48;
        size += 0.002f * (c(p.size) - size);
        ph = std::fmod(ph + 0.6f * n / kRate, 1.f);
        float g[N], len[N];
        for (int k = 0; k < N; k++) {
            len[k] = kLen[k] * size + (k < 4 ? 6 * std::sin(2 * kPi * (ph + k * 0.25f)) : 0);
            g[k] = frz ? 1.f : std::pow(10.f, -3 * len[k] / (c(p.decay) * kRate));
        }
        wet.to(c(p.mix), n);
        for (int i = 0; i < n; i++) {
            const float a = by.next(on && !frz);
            pre.push(0.5f * (L[i] + R[i]) * a);
            float x = pre.read(pd);
            for (int k = 0; k < 4; k++) {
                const float z = dif[k].at(kDif[k] - 1), v = x - 0.62f * z;
                dif[k].push(v);
                x = z + 0.62f * v;
            }
            float y[N], sum = 0;
            for (int k = 0; k < N; k++) {
                y[k] = line[k].read(len[k]) * g[k];
                if (!frz) y[k] = damp[k].lp(y[k], dk);
                sum += y[k];
            }
            sum *= 2.f / N;
            for (int k = 0; k < N; k++) line[k].push(y[k] - sum + (k & 1 ? -x : x) * 0.5f);
            const float w = wet.next() * 1.2f;
            L[i] += cut[0].hp(y[0] + y[2] - y[4] + y[6], lc) * w;
            R[i] += cut[1].hp(y[1] - y[3] + y[5] + y[7], lc) * w;
        }
    }
};

struct BusComp {
    Bypass by;
    OnePole sc[2];
    float gr = 0;
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.comp;
        const bool on = c.on(p.on);
        if (by.idle(on)) { gr = 0; return; }
        const float h = onePoleCoef(c(p.hpf)), att = pole(c(p.att)), rel = pole(c(p.rel));
        const float thr = c(p.thr), knee = c(p.knee), slope = 1 - 1 / c(p.ratio);
        const float mk = db2lin(c(p.makeup)), mix = c(p.mix);
        for (int i = 0; i < n; i++) {
            const float a = by.next(on) * mix;
            const float k = std::max(std::abs(sc[0].hp(L[i], h)), std::abs(sc[1].hp(R[i], h)));
            const float o = lin2db(k) - thr;
            float want = 0;
            if (2 * o > knee) want = o * slope;
            else if (2 * o > -knee && knee > 0) want = slope * (o + knee / 2) * (o + knee / 2) / (2 * knee);
            gr += (want > gr ? att : rel) * (want - gr);
            const float g = lerp(1, db2lin(-gr) * mk, a);
            L[i] *= g;
            R[i] *= g;
        }
    }
};

// Lookahead limiter: sliding minimum, release, then a box average. The average never
// exceeds the required gain, so the ceiling holds without clipping.
struct Limiter {
    static constexpr int kLook = 96, kDetect = 12;
    TruePeak tp[2];
    Delay d[2] = {Delay(512), Delay(512)};
    float need[kLook] = {}, box[kLook] = {};
    int idx = 0;
    double sum = kLook;
    float g = 1, out = 1, peak = 0;
    Limiter() { for (int i = 0; i < kLook; i++) need[i] = box[i] = 1; }
    void process(float* L, float* R, int n, const Ctx& c) {
        const auto& p = c.p.mst;
        const bool on = c.on(p.lim);
        // Small margin for the error of a 4x estimate.
        const float ceil = db2lin(c(p.ceil) - 0.15f), rel = pole(c(p.rel));
        for (int i = 0; i < n; i++) {
            const float pk = std::max({tp[0].run(L[i]), tp[1].run(R[i]), std::abs(L[i]), std::abs(R[i])});
            peak = std::max(peak, pk);
            need[idx] = on && pk > ceil ? ceil / pk : 1.f;
            float m = 1;
            for (float x : need) m = std::min(m, x);
            g = std::min(m, g + rel * (1 - g));
            sum += double(g) - box[idx];
            box[idx] = g;
            idx = (idx + 1) % kLook;
            out = float(sum / kLook);
            d[0].push(L[i]);
            d[1].push(R[i]);
            L[i] = d[0].at(kLook - 1 + kDetect - 1) * out;
            R[i] = d[1].at(kLook - 1 + kDetect - 1) * out;
        }
    }
};

}  // namespace djyx
