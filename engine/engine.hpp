// Signal path, modulation matrix, beat clock and metering.
#pragma once
#include <array>
#include <atomic>
#include <chrono>
#include <memory>

#include "modules.hpp"

namespace djyx {

inline constexpr int kMaxParams = 512, kBlock = 16, kSlots = 10, kSources = 12;
inline constexpr uint32_t kRing = 1u << 16;

enum Meter : int {
    InL, InR, OutL, OutR, InRms, OutRms, GrComp, GrLim, LufsM, LufsS, LufsI, TruePk, Corr, Load,
    Quantum, Running, DeckMode, FilterSide, Dyn0, Src0 = Dyn0 + kBands, DevDyn0 = Src0 + kSources,
    MeterCount = DevDyn0 + kBands
};

// Gated loudness following ITU-R BS.1770.
struct Loudness {
    SvfCoef shelf, hp;
    Svf f[2][2];
    double acc = 0;
    int count = 0, filled = 0, at = 0;
    std::array<double, 30> blk{};
    std::array<uint32_t, 800> hist{};
    float m = -100, s = -100, integrated = -100;
    Loudness() {
        shelf.set(Shape::HighShelf, 1500, 0.7072f, 4);
        hp.set(Shape::HighPass, 38.1f, 0.5f);
    }
    void reset() {
        hist.fill(0);
        blk.fill(0);
        filled = 0;
        m = s = integrated = -100;
    }
    static float lu(double ms) { return ms > 1e-10 ? float(-0.691 + 10 * std::log10(ms)) : -100.f; }
    void run(float l, float r) {
        const float a = f[0][1].run(hp, f[0][0].run(shelf, l)), b = f[1][1].run(hp, f[1][0].run(shelf, r));
        acc += double(a) * a + double(b) * b;
        if (++count < 4800) return;
        blk[at] = acc / count;
        at = (at + 1) % 30;
        filled = std::min(filled + 1, 30);
        acc = 0;
        count = 0;
        auto mean = [&](int n) {
            double t = 0;
            for (int i = 1; i <= n; i++) t += blk[(at + 30 - i) % 30];
            return t / n;
        };
        m = lu(mean(4));
        s = lu(mean(30));
        if (filled >= 4 && m > -70) hist[std::clamp(int((m + 70) * 10), 0, 799)]++;
        auto gated = [&](float gate) {
            double t = 0, n = 0;
            for (int i = 0; i < 800; i++) {
                const float v = -70 + (i + 0.5f) * 0.1f;
                if (v > gate) { t += hist[i] * std::pow(10., (v + 0.691) / 10); n += hist[i]; }
            }
            return n > 0 ? lu(t / n) : -100.f;
        };
        const float rel = gated(-70);
        integrated = rel > -99 ? gated(rel - 10) : -100;
    }
};

// Single-writer history the UI reads for spectrum, scope and beat tracking.
struct Ring {
    std::vector<std::atomic<float>> b = std::vector<std::atomic<float>>(kRing * 2);
    void put(uint64_t i, float l, float r) {
        const auto k = uint32_t(i & (kRing - 1)) * 2;
        b[k].store(l, std::memory_order_relaxed);
        b[k + 1].store(r, std::memory_order_relaxed);
    }
};

class Engine {
public:
    Params p;
    std::array<std::atomic<float>, kMaxParams> target{};
    std::array<std::atomic<float>, kMaxParams> live{};
    std::array<std::atomic<float>, MeterCount> meter{};
    std::atomic<double> beatOut{0};
    std::atomic<uint64_t> frameOut{0}, order;
    std::atomic<bool> resetLoudness{false}, resetState{false};
    Ring pre, post;

    static constexpr uint64_t defaultOrder() {
        uint64_t o = 0;
        for (int i = 0; i < kSlots; i++) o |= uint64_t(i) << (4 * i);
        return o;
    }
    static bool validOrder(uint64_t o) {
        unsigned seen = 0;
        for (int i = 0; i < kSlots; i++) seen |= 1u << ((o >> (4 * i)) & 15);
        return seen == (1u << kSlots) - 1;
    }

    Engine() : order(defaultOrder()) {
        for (size_t i = 0; i < p.defs.size(); i++) {
            const float n = p.defs[i].norm(p.defs[i].def);
            target[i] = smooth_[i] = used_[i] = n;
            live[i] = val_[i] = p.defs[i].denorm(n);
        }
        cur_ = order;
        for (int i = 0; i < kLfos; i++) rnd_[i] = 0.3f * float(i);
    }

    // beat = base + (frame - anchor) * bpm / 60 / rate
    void clock(double bpm, double anchor, double base) {
        while (lock_.test_and_set(std::memory_order_acquire)) {}
        next_ = {bpm, anchor, base};
        lock_.clear(std::memory_order_release);
    }

    void process(const float* il, const float* ir, float* ol, float* orr, int n) {
        const auto t0 = std::chrono::steady_clock::now();
#if defined(__SSE__)
        const unsigned csr = __builtin_ia32_stmxcsr();
        __builtin_ia32_ldmxcsr(csr | 0x8040);  // flush denormals
#endif
        if (resetState.exchange(false)) fresh();
        if (resetLoudness.exchange(false)) { loud_.reset(); tp_ = 0; }
        if (!lock_.test_and_set(std::memory_order_acquire)) {
            clk_ = next_;
            lock_.clear(std::memory_order_release);
        }
        for (int at = 0; at < n; at += kBlock) {
            const int k = std::min(kBlock, n - at);
            block(il + at, ir + at, ol + at, orr + at, k);
        }
#if defined(__SSE__)
        __builtin_ia32_ldmxcsr(csr);
#endif
        const double dt = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        load_ += 0.05f * (float(dt * kRate / n) - load_);
        publish(n);
    }

private:
    struct Clock { double bpm = 120, anchor = 0, base = 0; } clk_, next_;
    struct Chain {
        Isolator iso; ParametricEq eq, dev; SweepFilter filt; DeckBuffer deck; Crusher crush;
        Modulation mod; StepGate gate; Echo echo; Reverb verb; BusComp comp;
        Limiter lim;
        OnePole side[2], dc[2];
        Ramp in, out, width, pre;
    };
    std::unique_ptr<Chain> c_ = std::make_unique<Chain>();
    std::atomic_flag lock_ = ATOMIC_FLAG_INIT;
    std::array<float, kMaxParams> smooth_{}, used_{}, val_{}, off_{};
    uint64_t frame_ = 0, cur_ = 0;
    Bypass dry_;
    float fade_ = 1, pk_[4] = {}, rms_[2] = {}, cxy_ = 0, cxx_ = 0, cyy_ = 0, tp_ = 0, load_ = 0;
    float src_[kSources] = {}, rnd_[kLfos] = {}, grLim_ = 0;
    double lfoPh_[kLfos] = {};
    int64_t lfoCyc_[kLfos] = {};
    uint32_t seed_ = 0x9E3779B9;
    Follower env_, envLo_;
    OnePole lo_;
    Loudness loud_;

    // Clears every delay line in place: the audio thread must not allocate.
    void fresh() {
        auto& c = *c_;
        c.iso = {}; c.filt = {};
        c.eq = {}; c.dev = {};
        for (int i = 0; i < 2; i++) {
            c.echo.d[i].clear(); c.mod.d[i].clear(); c.lim.d[i].clear();
            c.echo.hp[i] = c.echo.lp[i] = {};
            c.verb.cut[i] = c.side[i] = c.dc[i] = c.comp.sc[i] = {};
            c.mod.fb[i] = 0;
            for (float& z : c.mod.ap[i]) z = 0;
            for (float& z : c.lim.tp[i].z) z = 0;
            c.crush.hold[i] = 0;
        }
        for (auto& l : c.verb.line) l.clear();
        for (auto& l : c.verb.dif) l.clear();
        for (auto& d : c.verb.damp) d = {};
        c.verb.pre.clear();
        c.deck.valid = c.deck.w;
        c.deck.xf = 0;
        c.echo.env = {}; c.comp.gr = 0; c.gate.g = 1;
        c.lim.sum = kLookSum; c.lim.g = 1;
        for (int i = 0; i < Limiter::kLook; i++) c.lim.need[i] = c.lim.box[i] = 1;
        env_ = envLo_ = {}; lo_ = {};
        for (auto& s : loud_.f) for (auto& f : s) f = {};
        loud_.acc = 0;
        rms_[0] = rms_[1] = cxy_ = cxx_ = cyy_ = 0;
        for (float& x : pk_) x = 0;
    }
    static constexpr double kLookSum = Limiter::kLook;

    float random() {
        seed_ ^= seed_ << 13; seed_ ^= seed_ >> 17; seed_ ^= seed_ << 5;
        return float(seed_) / 2147483648.f - 1.f;
    }

    void sources(double beat, int n) {
        for (int i = 0; i < kLfos; i++) {
            const auto& l = p.lfo[i];
            lfoPh_[i] = val_[l.sync] > 0.5f ? beat / kDiv[int(val_[l.rate])]
                                            : lfoPh_[i] + val_[l.hz] * n / kRate;
            const double t = lfoPh_[i] + val_[l.phase];
            const auto cyc = int64_t(std::floor(t));
            const float x = float(t - double(cyc));
            if (cyc != lfoCyc_[i]) { lfoCyc_[i] = cyc; rnd_[i] = random(); }
            float y = 0;
            switch (int(val_[l.shape])) {
                case 0: y = std::sin(2 * kPi * x); break;
                case 1: y = 1 - 4 * std::abs(x - 0.5f); break;
                case 2: y = 1 - 2 * x; break;
                case 3: y = 2 * x - 1; break;
                case 4: y = x < 0.5f ? 1 : -1; break;
                default: y = rnd_[i];
            }
            src_[1 + i] = y;
        }
        src_[5] = std::min(1.f, env_.z);
        src_[6] = std::min(1.f, envLo_.z);
        src_[7] = c_->gate.level;
        for (int i = 0; i < kMacros; i++) src_[8 + i] = val_[p.macro[i]];
    }

    void params() {
        const int count = int(p.defs.size()), first = p.mx[0].src;
        off_.fill(0);
        for (const auto& r : p.mx) {
            const int s = int(val_[r.src]), d = int(val_[r.dst]) - 1;
            if (s > 0 && d >= 0 && d < first) off_[d] += src_[s] * val_[r.amt];
        }
        for (int i = 0; i < count; i++) {
            const auto& d = p.defs[i];
            const float t = target[i].load(std::memory_order_relaxed);
            if (d.curve >= Int) smooth_[i] = t;
            else if (std::abs(t - smooth_[i]) < 1e-5f) smooth_[i] = t;
            else smooth_[i] += 0.035f * (t - smooth_[i]);
            const float n = std::clamp(smooth_[i] + off_[i], 0.f, 1.f);
            if (n != used_[i]) {
                used_[i] = n;
                val_[i] = d.denorm(n);
            }
        }
    }

    void block(const float* il, const float* ir, float* L, float* R, int n) {
        const double beat = std::max(0.0, clk_.base + (double(frame_) - clk_.anchor) * clk_.bpm / (60.0 * kRate));
        sources(beat, n);
        params();
        auto& c = *c_;
        const Ctx x{p, val_.data(), beat, 60.0 * kRate / clk_.bpm, frame_};
        const float ea = pole(val_[p.env.att]), er = pole(val_[p.env.rel]), el = onePoleCoef(140);
        const float dc = onePoleCoef(4);
        c.in.to(db2lin(val_[p.in.gain]) * (x.on(p.in.inv) ? -1.f : 1.f), n);
        const bool swap = x.on(p.in.swap);
        for (int i = 0; i < n; i++) {
            const float g = c.in.next();
            float l = il[i], r = ir[i];
            if (!std::isfinite(l) || !std::isfinite(r)) l = r = 0;
            if (swap) std::swap(l, r);
            L[i] = c.dc[0].hp(l, dc) * g;
            R[i] = c.dc[1].hp(r, dc) * g;
            pre.put(frame_ + i, L[i], R[i]);
            const float m = 0.5f * (L[i] + R[i]);
            env_.run(std::abs(m), ea, er);
            envLo_.run(std::abs(lo_.lp(m, el)), ea, er);
        }
        level(L, R, n, 0);

        // Repatching fades the bus out, swaps the chain and fades back in.
        const uint64_t want = order.load(std::memory_order_relaxed);
        if (want != cur_ && fade_ <= 0) cur_ = want;
        const float to = want != cur_ ? 0.f : 1.f;
        float dl[kBlock], dr[kBlock];
        std::copy_n(L, n, dl);
        std::copy_n(R, n, dr);
        for (int s = 0; s < kSlots; s++) {
            switch ((cur_ >> (4 * s)) & 15) {
                case 0: c.iso.process(L, R, n, x); break;
                case 1: c.eq.process(L, R, n, x, 0); break;
                case 2: c.filt.process(L, R, n, x); break;
                case 3: c.deck.process(L, R, n, x); break;
                case 4: c.crush.process(L, R, n, x); break;
                case 5: c.mod.process(L, R, n, x); break;
                case 6: c.gate.process(L, R, n, x); break;
                case 7: c.echo.process(L, R, n, x); break;
                case 8: c.verb.process(L, R, n, x); break;
                case 9: c.comp.process(L, R, n, x); break;
            }
        }
        const float mono = onePoleCoef(val_[p.mst.mono]);
        const bool bass = val_[p.mst.mono] > 21;
        c.width.to(val_[p.mst.width], n);
        c.out.to(val_[p.mst.gain] <= -59.5f ? 0.f : db2lin(val_[p.mst.gain]), n);
        for (int i = 0; i < n; i++) {
            fade_ = to > fade_ ? std::min(to, fade_ + 1 / 240.f) : std::max(to, fade_ - 1 / 240.f);
            const float g = c.out.next() * fade_, w = c.width.next();
            const float m = 0.5f * (L[i] + R[i]);
            float s = 0.5f * (L[i] - R[i]);
            const float h = c.side[1].hp(c.side[0].hp(s, mono), mono);
            s = (bass ? h : s) * w;
            const float a = dry_.next(x.on(p.mst.dry));  // A/B against the unprocessed input
            L[i] = lerp((m + s) * g, dl[i], a);
            R[i] = lerp((m - s) * g, dr[i], a);
        }
        c.pre.to(x.on(p.eq[1].on) ? db2lin(val_[p.dq_gain]) : 1.f, n);
        for (int i = 0; i < n; i++) {
            const float g = c.pre.next();
            L[i] *= g;
            R[i] *= g;
        }
        c.dev.process(L, R, n, x, 1);
        c.lim.process(L, R, n, x);

        bool bad = false;
        for (int i = 0; i < n; i++) bad |= !std::isfinite(L[i]) || !std::isfinite(R[i]);
        if (bad) {
            std::fill_n(L, n, 0.f);
            std::fill_n(R, n, 0.f);
            fresh();
        }
        tp_ = std::max(tp_, c.lim.peak * c.lim.out);
        c.lim.peak = 0;
        grLim_ = std::max(grLim_ * 0.9985f, -lin2db(c.lim.out));
        for (int i = 0; i < n; i++) {
            post.put(frame_ + i, L[i], R[i]);
            loud_.run(L[i], R[i]);
            cxy_ += 0.0004f * (L[i] * R[i] - cxy_);
            cxx_ += 0.0004f * (L[i] * L[i] - cxx_);
            cyy_ += 0.0004f * (R[i] * R[i] - cyy_);
        }
        level(L, R, n, 1);
        frame_ += n;
        frameOut.store(frame_, std::memory_order_release);
        beatOut.store(beat, std::memory_order_relaxed);
    }

    void level(const float* L, const float* R, int n, int at) {
        float l = 0, r = 0, e = 0;
        for (int i = 0; i < n; i++) {
            l = std::max(l, std::abs(L[i]));
            r = std::max(r, std::abs(R[i]));
            e += 0.5f * (L[i] * L[i] + R[i] * R[i]);
        }
        const float fall = std::exp(-float(n) / (0.18f * kRate));
        pk_[at * 2] = std::max(l, pk_[at * 2] * fall);
        pk_[at * 2 + 1] = std::max(r, pk_[at * 2 + 1] * fall);
        rms_[at] += (1 - std::exp(-float(n) / (0.3f * kRate))) * (e / n - rms_[at]);
    }

    void publish(int n) {
        auto set = [&](int i, float v) { meter[i].store(v, std::memory_order_relaxed); };
        for (int i = 0; i < 4; i++) set(InL + i, lin2db(pk_[i]));
        set(InRms, lin2db(std::sqrt(rms_[0])));
        set(OutRms, lin2db(std::sqrt(rms_[1])));
        set(GrComp, c_->comp.gr);
        set(GrLim, grLim_);
        set(LufsM, loud_.m);
        set(LufsS, loud_.s);
        set(LufsI, loud_.integrated);
        set(TruePk, lin2db(tp_));
        const float den = std::sqrt(cxx_ * cyy_);
        set(Corr, den > 1e-9f ? cxy_ / den : 0);
        set(Load, load_);
        set(Quantum, float(n));
        set(DeckMode, float(c_->deck.mode));
        set(FilterSide, c_->filt.high ? 1.f : -1.f);
        for (int i = 0; i < kBands; i++) {
            set(Dyn0 + i, c_->eq.b[i].dyn);
            set(DevDyn0 + i, c_->dev.b[i].dyn);
        }
        for (int i = 0; i < kSources; i++) set(Src0 + i, src_[i]);
        for (size_t i = 0; i < p.defs.size(); i++) live[i].store(used_[i], std::memory_order_relaxed);
    }
};

}  // namespace djyx
