// Parameter table: the single source of truth shared by the DSP and the UI.
#pragma once
#include <algorithm>
#include <cmath>
#include <string>
#include <vector>

namespace djyx {

enum Curve : int { Lin = 0, Log = 1, Int = 2, Bool = 3 };

struct ParamDef {
    std::string name;
    float lo, hi, def;
    int curve;
    std::string unit, labels;

    float denorm(float n) const {
        switch (curve) {
            case Log: return lo * std::pow(hi / lo, n);
            case Int: return std::round(lo + n * (hi - lo));
            case Bool: return n >= 0.5f ? 1.f : 0.f;
            default: return lo + n * (hi - lo);
        }
    }
    float norm(float v) const {
        v = std::clamp(v, lo, hi);
        return curve == Log ? std::log(v / lo) / std::log(hi / lo) : (v - lo) / (hi - lo);
    }
};

// Note lengths, in beats.
inline constexpr float kDiv[] = {1 / 8.f, 1 / 6.f, 1 / 4.f, 1 / 3.f, 1 / 2.f, 3 / 4.f,
                                 1.f, 1.5f, 2.f, 4.f, 8.f, 16.f, 32.f};
inline const char* kDivLabels = "1/32,1/16T,1/16,1/8T,1/8,1/8D,1/4,1/4D,1/2,1BAR,2BAR,4BAR,8BAR";

inline constexpr int kBands = 8, kLfos = 4, kMacros = 4, kRoutes = 16, kSteps = 16;

struct Params {
    std::vector<ParamDef> defs;

    struct { int gain, inv, swap; } in;
    struct { int on, low, mid, high, klow, kmid, khigh, f1, f2; } iso;
    // Two equalisers: 0 "eq" is creative and lives in the chain, 1 "dq" corrects the output device.
    struct Band { int on, type, freq, gain, q, ch, thr, range; };
    struct { int on, listen; Band b[kBands]; } eq[2];
    int dq_gain;
    struct { int on, pos, res, slope, drive; } filt;
    struct { int on, roll, rev, brake, div, quant, stop; } deck;
    struct { int on, bits, down, drive, mix; } crush;
    struct { int on, type, sync, rate, hz, depth, fb, center, mix; } mod;
    struct { int on, rate, depth, smooth, step[kSteps]; } gate;
    struct { int on, div, fb, hp, lp, ping, duck, mix, freeze; } echo;
    struct { int on, pre, size, decay, damp, lowcut, mix, freeze; } verb;
    struct { int on, thr, ratio, att, rel, knee, hpf, makeup, mix; } comp;
    struct { int width, mono, gain, lim, ceil, rel, dry; } mst;
    struct { int sync, rate, hz, shape, phase; } lfo[kLfos];
    struct { int att, rel; } env;
    int macro[kMacros];
    struct { int src, dst, amt; } mx[kRoutes];

    int add(std::string n, float lo, float hi, float def, int c = Lin, std::string u = "",
            std::string l = "") {
        defs.push_back({std::move(n), lo, hi, def, c, std::move(u), std::move(l)});
        return int(defs.size()) - 1;
    }
    int flag(std::string n, bool def = false) { return add(std::move(n), 0, 1, def, Bool); }
    int pick(std::string n, int def, std::string labels) {
        int count = 1 + int(std::count(labels.begin(), labels.end(), ','));
        return add(std::move(n), 0, float(count - 1), float(def), Int, "", std::move(labels));
    }

    Params() {
        in.gain = add("in.gain", -24, 24, 0, Lin, "dB");
        in.inv = flag("in.inv");
        in.swap = flag("in.swap");

        iso.on = flag("iso.on", true);
        iso.low = add("iso.low", -60, 12, 0, Lin, "dB");
        iso.mid = add("iso.mid", -60, 12, 0, Lin, "dB");
        iso.high = add("iso.high", -60, 12, 0, Lin, "dB");
        iso.klow = flag("iso.klow");
        iso.kmid = flag("iso.kmid");
        iso.khigh = flag("iso.khigh");
        iso.f1 = add("iso.f1", 60, 600, 220, Log, "Hz");
        iso.f2 = add("iso.f2", 1000, 8000, 2800, Log, "Hz");

        const float f[kBands] = {32, 80, 200, 500, 1200, 3000, 7500, 14000};
        const int t[kBands] = {4, 1, 0, 0, 0, 0, 0, 2};
        for (int l = 0; l < 2; l++) {
            const std::string layer = l ? "dq" : "eq";
            eq[l].on = flag(layer + ".on", true);
            eq[l].listen = add(layer + ".listen", 0, kBands, 0, Int);
            for (int i = 0; i < kBands; i++) {
                auto p = layer + std::to_string(i + 1) + ".";
                auto& b = eq[l].b[i];
                b.on = flag(p + "on", i != 0);
                b.type = pick(p + "type", t[i], "BELL,LSH,HSH,LP,HP,NOTCH,BP");
                b.freq = add(p + "freq", 20, 20000, f[i], Log, "Hz");
                b.gain = add(p + "gain", -24, 24, 0, Lin, "dB");
                b.q = add(p + "q", 0.1f, 24, 0.71f, Log, "");
                b.ch = pick(p + "ch", 0, "ST,MID,SIDE,L,R");
                b.thr = add(p + "thr", -60, 0, -24, Lin, "dB");
                b.range = add(p + "range", -18, 18, 0, Lin, "dB");
            }
        }
        dq_gain = add("dq.gain", -24, 12, 0, Lin, "dB");

        filt.on = flag("filt.on", true);
        filt.pos = add("filt.pos", -1, 1, 0);
        filt.res = add("filt.res", 0.5f, 12, 0.9f, Log, "Q");
        filt.slope = pick("filt.slope", 1, "12,24");
        filt.drive = add("filt.drive", 0, 24, 0, Lin, "dB");

        deck.on = flag("deck.on", true);
        deck.roll = flag("deck.roll");
        deck.rev = flag("deck.rev");
        deck.brake = flag("deck.brake");
        deck.div = pick("deck.div", 4, "1/32,1/16T,1/16,1/8T,1/8,1/8D,1/4,1/4D,1/2,1BAR");
        deck.quant = flag("deck.quant", true);
        deck.stop = add("deck.stop", 0.1f, 6, 1.2f, Log, "s");

        crush.on = flag("crush.on");
        crush.bits = add("crush.bits", 1, 16, 10, Lin, "bit");
        crush.down = add("crush.down", 1, 64, 4, Log, "x");
        crush.drive = add("crush.drive", 0, 36, 0, Lin, "dB");
        crush.mix = add("crush.mix", 0, 1, 1, Lin, "%");

        mod.on = flag("mod.on");
        mod.type = pick("mod.type", 0, "FLANGE,PHASE,CHORUS");
        mod.sync = flag("mod.sync", true);
        mod.rate = pick("mod.rate", 10, kDivLabels);
        mod.hz = add("mod.hz", 0.02f, 12, 0.3f, Log, "Hz");
        mod.depth = add("mod.depth", 0, 1, 0.7f, Lin, "%");
        mod.fb = add("mod.fb", -0.95f, 0.95f, 0.55f, Lin, "");
        mod.center = add("mod.center", 100, 6000, 900, Log, "Hz");
        mod.mix = add("mod.mix", 0, 1, 0.5f, Lin, "%");

        gate.on = flag("gate.on");
        gate.rate = pick("gate.rate", 2, "1/32,1/16T,1/16,1/8T,1/8,1/8D,1/4");
        gate.depth = add("gate.depth", 0, 1, 1, Lin, "%");
        gate.smooth = add("gate.smooth", 0.3f, 60, 3, Log, "ms");
        const float pat[kSteps] = {1, 0, 1, 1, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1, 0, 1};
        for (int i = 0; i < kSteps; i++)
            gate.step[i] = add("gate.s" + std::to_string(i + 1), 0, 1, pat[i]);

        echo.on = flag("echo.on");
        echo.div = pick("echo.div", 5, "1/32,1/16T,1/16,1/8T,1/8,1/8D,1/4,1/4D,1/2,1BAR");
        echo.fb = add("echo.fb", 0, 1.1f, 0.55f, Lin, "%");
        echo.hp = add("echo.hp", 20, 4000, 180, Log, "Hz");
        echo.lp = add("echo.lp", 400, 20000, 6500, Log, "Hz");
        echo.ping = add("echo.ping", 0, 1, 0.6f, Lin, "%");
        echo.duck = add("echo.duck", 0, 1, 0.2f, Lin, "%");
        echo.mix = add("echo.mix", 0, 1, 0.4f, Lin, "%");
        echo.freeze = flag("echo.freeze");

        verb.on = flag("verb.on");
        verb.pre = add("verb.pre", 0, 250, 18, Lin, "ms");
        verb.size = add("verb.size", 0.3f, 1.6f, 1, Lin, "x");
        verb.decay = add("verb.decay", 0.2f, 30, 2.8f, Log, "s");
        verb.damp = add("verb.damp", 500, 20000, 6000, Log, "Hz");
        verb.lowcut = add("verb.lowcut", 20, 2000, 200, Log, "Hz");
        verb.mix = add("verb.mix", 0, 1, 0.25f, Lin, "%");
        verb.freeze = flag("verb.freeze");

        comp.on = flag("comp.on");
        comp.thr = add("comp.thr", -48, 0, -16, Lin, "dB");
        comp.ratio = add("comp.ratio", 1, 20, 2.5f, Log, ":1");
        comp.att = add("comp.att", 0.1f, 100, 12, Log, "ms");
        comp.rel = add("comp.rel", 10, 1500, 160, Log, "ms");
        comp.knee = add("comp.knee", 0, 18, 6, Lin, "dB");
        comp.hpf = add("comp.hpf", 20, 500, 90, Log, "Hz");
        comp.makeup = add("comp.makeup", -6, 18, 0, Lin, "dB");
        comp.mix = add("comp.mix", 0, 1, 1, Lin, "%");

        mst.width = add("mst.width", 0, 2, 1, Lin, "x");
        mst.mono = add("mst.mono", 20, 500, 20, Log, "Hz");
        mst.gain = add("mst.gain", -60, 12, 0, Lin, "dB");
        mst.lim = flag("mst.lim", true);
        mst.ceil = add("mst.ceil", -12, 0, -1, Lin, "dB");
        mst.rel = add("mst.rel", 5, 1000, 90, Log, "ms");
        mst.dry = flag("mst.dry");

        const int lr[kLfos] = {6, 9, 10, 12};
        for (int i = 0; i < kLfos; i++) {
            auto p = "lfo" + std::to_string(i + 1) + ".";
            lfo[i].sync = flag(p + "sync", true);
            lfo[i].rate = pick(p + "rate", lr[i], kDivLabels);
            lfo[i].hz = add(p + "hz", 0.01f, 40, 1, Log, "Hz");
            lfo[i].shape = pick(p + "shape", 0, "SIN,TRI,SAW,RAMP,SQR,S+H");
            lfo[i].phase = add(p + "phase", 0, 1, 0, Lin, "");
        }
        env.att = add("env.att", 0.5f, 200, 5, Log, "ms");
        env.rel = add("env.rel", 5, 2000, 140, Log, "ms");
        for (int i = 0; i < kMacros; i++)
            macro[i] = add("macro" + std::to_string(i + 1), 0, 1, 0);

        for (int i = 0; i < kRoutes; i++) {
            auto p = "mx" + std::to_string(i + 1) + ".";
            mx[i].src = pick(p + "src", 0, "---,LFO1,LFO2,LFO3,LFO4,ENV,ENVLO,SEQ,MAC1,MAC2,MAC3,MAC4");
            mx[i].dst = add(p + "dst", 0, 511, 0, Int);  // 0 = none, otherwise parameter index + 1
            mx[i].amt = add(p + "amt", -1, 1, 0);
        }
    }
};

}  // namespace djyx
