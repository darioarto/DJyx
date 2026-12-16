// C interface loaded by the Python front end.
#include <unistd.h>

#include "pipewire.hpp"

using namespace djyx;

struct Djyx {
    Engine engine;
    Host host{engine};
};

extern "C" {

struct DjyxParam {
    const char *name, *unit, *labels;
    float lo, hi, def;
    int curve;
};

Djyx* djyx_new() { return new Djyx; }
void djyx_free(Djyx* d) { delete d; }
int djyx_start(Djyx* d, int quantum) { return d->host.start(quantum); }
void djyx_stop(Djyx* d) { d->host.stop(); }

int djyx_count(Djyx* d) { return int(d->engine.p.defs.size()); }
void djyx_param(Djyx* d, int i, DjyxParam* o) {
    const auto& p = d->engine.p.defs[size_t(i)];
    *o = {p.name.c_str(), p.unit.c_str(), p.labels.c_str(), p.lo, p.hi, p.def, p.curve};
}
void djyx_set(Djyx* d, int i, float norm) {
    if (i >= 0 && i < djyx_count(d) && std::isfinite(norm)) d->engine.target[size_t(i)] = std::clamp(norm, 0.f, 1.f);
}
int djyx_order(Djyx* d, uint64_t o) {
    if (!Engine::validOrder(o)) return 0;
    d->engine.order = o;
    return 1;
}
void djyx_clock(Djyx* d, double bpm, double anchor, double base) {
    if (bpm >= 20 && bpm <= 400) d->engine.clock(bpm, anchor, base);
}
void djyx_reset(Djyx* d, int state) {
    d->engine.resetLoudness = true;
    if (state) d->engine.resetState = true;
}
int djyx_meters(Djyx* d, float* out, double* beat, uint64_t* frame) {
    for (int i = 0; i < MeterCount; i++) out[i] = d->engine.meter[size_t(i)];
    *beat = d->engine.beatOut;
    *frame = d->engine.frameOut;
    return MeterCount;
}
void djyx_live(Djyx* d, float* out) {
    for (int i = 0; i < djyx_count(d); i++) out[i] = d->engine.live[size_t(i)];
}
// Copies the n frames that end at frame `end`, interleaved. which: 0 input, 1 output.
void djyx_history(Djyx* d, int which, uint64_t end, float* out, int n) {
    const auto& r = which ? d->engine.post : d->engine.pre;
    for (int i = 0; i < n; i++) {
        const uint64_t f = end - uint64_t(n) + uint64_t(i);
        const bool ok = end + uint64_t(i) >= uint64_t(n);
        const auto k = uint32_t(f & (kRing - 1)) * 2;
        out[2 * i] = ok ? r.b[k].load(std::memory_order_relaxed) : 0;
        out[2 * i + 1] = ok ? r.b[k + 1].load(std::memory_order_relaxed) : 0;
    }
}
void djyx_process(Djyx* d, const float* l, const float* r, float* ol, float* orr, int n) {
    d->engine.process(l, r, ol, orr, n);
}
}
