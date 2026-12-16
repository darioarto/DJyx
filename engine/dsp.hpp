// DSP building blocks. Everything runs at a fixed 48 kHz.
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

namespace djyx {

inline constexpr float kRate = 48000.f;
inline constexpr float kPi = 3.14159265358979f;

inline float db2lin(float db) { return std::exp(db * 0.1151292546f); }
inline float lin2db(float x) { return 20.f * std::log10(std::max(x, 1e-7f)); }
inline float pole(float ms) { return 1.f - std::exp(-1000.f / (ms * kRate)); }
inline float lerp(float a, float b, float t) { return a + (b - a) * t; }

// Linear per-sample ramp across one control block.
struct Ramp {
    float cur = 0, inc = 0;
    void to(float target, int n) { inc = (target - cur) / float(n); }
    float next() { return cur += inc; }
};

enum class Shape { Bell, LowShelf, HighShelf, LowPass, HighPass, Notch, BandPass };

struct SvfCoef {
    float a1 = 1, a2 = 0, a3 = 0, m0 = 1, m1 = 0, m2 = 0;

    void set(Shape s, float f, float q, float db = 0) {
        float g = std::tan(kPi * std::clamp(f, 5.f, kRate * 0.49f) / kRate);
        float k = 1.f / q, A = std::exp(db * 0.0575646273f);
        switch (s) {
            case Shape::Bell: k = 1.f / (q * A); m0 = 1; m1 = k * (A * A - 1); m2 = 0; break;
            case Shape::LowShelf: g /= std::sqrt(A); m0 = 1; m1 = k * (A - 1); m2 = A * A - 1; break;
            case Shape::HighShelf: g *= std::sqrt(A); m0 = A * A; m1 = k * (1 - A) * A; m2 = 1 - A * A; break;
            case Shape::LowPass: m0 = 0; m1 = 0; m2 = 1; break;
            case Shape::HighPass: m0 = 1; m1 = -k; m2 = -1; break;
            case Shape::Notch: m0 = 1; m1 = -k; m2 = 0; break;
            case Shape::BandPass: m0 = 0; m1 = k; m2 = 0; break;
        }
        a1 = 1.f / (1.f + g * (g + k));
        a2 = g * a1;
        a3 = g * a2;
    }
};

// Trapezoidal state variable filter: stable under audio-rate modulation.
struct Svf {
    float s1 = 0, s2 = 0;
    float run(const SvfCoef& c, float x) {
        float v3 = x - s2;
        float v1 = c.a1 * s1 + c.a2 * v3;
        float v2 = s2 + c.a2 * s1 + c.a3 * v3;
        s1 = 2 * v1 - s1;
        s2 = 2 * v2 - s2;
        return c.m0 * x + c.m1 * v1 + c.m2 * v2;
    }
};

struct OnePole {
    float z = 0;
    float lp(float x, float a) { return z += a * (x - z); }
    float hp(float x, float a) { return x - lp(x, a); }
};
inline float onePoleCoef(float hz) { return 1.f - std::exp(-2.f * kPi * hz / kRate); }

struct Follower {
    float z = 0;
    float run(float x, float att, float rel) { return z += (x > z ? att : rel) * (x - z); }
};

// Power-of-two ring with fractional reads.
struct Delay {
    std::vector<float> b;
    uint32_t mask, w = 0;
    explicit Delay(uint32_t size = 8192) : b(size, 0.f), mask(size - 1) {}
    void push(float x) { b[w++ & mask] = x; }
    float at(uint32_t d) const { return b[(w - 1 - d) & mask]; }
    float read(float d) const {
        auto i = uint32_t(d);
        return lerp(at(i), at(i + 1), d - float(i));
    }
    void clear() { std::fill(b.begin(), b.end(), 0.f); }
};

// Four-phase polyphase interpolator used to estimate inter-sample peaks.
struct TruePeak {
    static constexpr int kTaps = 24;
    float h[4][kTaps], z[kTaps * 2] = {};
    int p = 0;
    TruePeak() {
        for (int ph = 0; ph < 4; ph++) {
            float sum = 0;
            for (int i = 0; i < kTaps; i++) {
                float x = float(i) - 11.f - ph * 0.25f;
                float s = std::abs(x) < 1e-6f ? 1.f : std::sin(kPi * x) / (kPi * x);
                float w = 0.5f + 0.5f * std::cos(kPi * x / 12.5f);
                sum += h[ph][i] = s * w;
            }
            for (float& c : h[ph]) c /= sum;
        }
    }
    float run(float x) {
        p = p ? p - 1 : kTaps - 1;
        z[p] = z[p + kTaps] = x;
        float m = 0;
        for (auto& ph : h) {
            float a = 0;
            for (int i = 0; i < kTaps; i++) a += ph[i] * z[p + i];
            m = std::max(m, std::abs(a));
        }
        return m;
    }
};

}  // namespace djyx
