// Virtual sink "djyx" feeding the engine, and the stream that plays the result.
#pragma once
#include <pipewire/pipewire.h>
#include <unistd.h>
#include <spa/param/audio/format-utils.h>

#include "engine.hpp"

namespace djyx {

class Host {
public:
    explicit Host(Engine& e) : e_(e) {}
    ~Host() { stop(); }

    bool start(int quantum) {
        if (loop_) return true;
        pw_init(nullptr, nullptr);
        loop_ = pw_thread_loop_new("djyx", nullptr);
        if (!loop_) return false;
        pw_thread_loop_lock(loop_);
        ctx_ = pw_context_new(pw_thread_loop_get_loop(loop_), nullptr, 0);
        core_ = ctx_ ? pw_context_connect(ctx_, nullptr, 0) : nullptr;
        bool ok = core_ && open(quantum) && pw_thread_loop_start(loop_) == 0;
        pw_thread_loop_unlock(loop_);
        if (!ok) stop();
        return ok;
    }

    void stop() {
        if (!loop_) return;
        pw_thread_loop_stop(loop_);
        if (in_) pw_stream_destroy(in_);
        if (out_) pw_stream_destroy(out_);
        if (core_) pw_core_disconnect(core_);
        if (ctx_) pw_context_destroy(ctx_);
        pw_thread_loop_destroy(loop_);
        in_ = out_ = nullptr;
        core_ = nullptr;
        ctx_ = nullptr;
        loop_ = nullptr;
        e_.meter[Running] = 0;
        pw_deinit();
    }

private:
    Engine& e_;
    pw_thread_loop* loop_ = nullptr;
    pw_context* ctx_ = nullptr;
    pw_core* core_ = nullptr;
    pw_stream *in_ = nullptr, *out_ = nullptr;

    static constexpr int kMax = 8192;
    float tmp_[2][kMax] = {};

    bool open(int quantum) {
        const auto lat = std::to_string(quantum) + "/48000";
        const auto group = "djyx-" + std::to_string(getpid());
        auto props = [&](const char* cls, const char* name, const char* desc) {
            return pw_properties_new(PW_KEY_MEDIA_CLASS, cls, PW_KEY_NODE_NAME, name,
                                     PW_KEY_NODE_DESCRIPTION, desc, PW_KEY_APP_NAME, "DJyx",
                                     PW_KEY_NODE_LATENCY, lat.c_str(), PW_KEY_NODE_GROUP, group.c_str(),
                                     PW_KEY_NODE_LINK_GROUP, group.c_str(), PW_KEY_NODE_VIRTUAL, "true",
                                     nullptr);
        };
        auto* a = props("Audio/Sink", "djyx", "DJyx");
        pw_properties_set(a, PW_KEY_PRIORITY_SESSION, "0");  // never chosen as the default sink
        auto* b = props("Stream/Output/Audio", "djyx.out", "DJyx output");
        pw_properties_set(b, PW_KEY_MEDIA_NAME, "DJyx");
        in_ = pw_stream_new(core_, "djyx", a);
        out_ = pw_stream_new(core_, "djyx.out", b);
        if (!in_ || !out_) return false;

        static const pw_stream_events ie = [] {
            pw_stream_events v{};
            v.version = PW_VERSION_STREAM_EVENTS;
            v.process = [](void* d) { pw_stream_trigger_process(static_cast<Host*>(d)->out_); };
            v.state_changed = [](void* d, pw_stream_state, pw_stream_state s, const char*) {
                static_cast<Host*>(d)->e_.meter[Running] = s == PW_STREAM_STATE_STREAMING;
            };
            return v;
        }();
        static const pw_stream_events oe = [] {
            pw_stream_events v{};
            v.version = PW_VERSION_STREAM_EVENTS;
            v.process = [](void* d) { static_cast<Host*>(d)->render(); };
            return v;
        }();
        pw_stream_add_listener(in_, &hi_, &ie, this);
        pw_stream_add_listener(out_, &ho_, &oe, this);

        uint8_t buf[1024];
        spa_pod_builder pb = SPA_POD_BUILDER_INIT(buf, sizeof buf);
        spa_audio_info_raw info{};
        info.format = SPA_AUDIO_FORMAT_F32P;
        info.rate = uint32_t(kRate);
        info.channels = 2;
        info.position[0] = SPA_AUDIO_CHANNEL_FL;
        info.position[1] = SPA_AUDIO_CHANNEL_FR;
        const spa_pod* fmt[1] = {spa_format_audio_raw_build(&pb, SPA_PARAM_EnumFormat, &info)};
        const int base = PW_STREAM_FLAG_MAP_BUFFERS | PW_STREAM_FLAG_RT_PROCESS;
        // ASYNC: the input buffer is consumed later, from the output stream's process callback.
        return pw_stream_connect(in_, PW_DIRECTION_INPUT, PW_ID_ANY,
                                 pw_stream_flags(base | PW_STREAM_FLAG_ASYNC), fmt, 1) >= 0 &&
               pw_stream_connect(out_, PW_DIRECTION_OUTPUT, PW_ID_ANY,
                                 pw_stream_flags(base | PW_STREAM_FLAG_AUTOCONNECT | PW_STREAM_FLAG_TRIGGER),
                                 fmt, 1) >= 0;
    }

    void render() {
        pw_buffer* o = pw_stream_dequeue_buffer(out_);
        pw_buffer *i = nullptr, *t;
        while ((t = pw_stream_dequeue_buffer(in_))) {  // keep only the newest input
            if (i) pw_stream_queue_buffer(in_, i);
            i = t;
        }
        if (o && i) {
            auto *ib = i->buffer, *ob = o->buffer;
            auto& c0 = *ib->datas[0].chunk;
            uint32_t n = std::min({c0.size / 4, ob->datas[0].maxsize / 4, uint32_t(kMax)});
            const float* src[2];
            float* dst[2];
            bool ok = ib->n_datas >= 2 && ob->n_datas >= 2;
            for (int ch = 0; ok && ch < 2; ch++) {
                auto& d = ib->datas[ch];
                dst[ch] = static_cast<float*>(ob->datas[ch].data);
                ok = d.data && dst[ch];
                if (!ok) break;
                const uint32_t off = std::min(d.chunk->offset, d.maxsize);
                n = std::min(n, (d.maxsize - off) / 4);
                src[ch] = reinterpret_cast<const float*>(static_cast<uint8_t*>(d.data) + off);
            }
            if (!ok) n = 0;
            if (n) {
                for (int ch = 0; ch < 2; ch++) std::copy_n(src[ch], n, tmp_[ch]);
                e_.process(tmp_[0], tmp_[1], dst[0], dst[1], int(n));
            }
            for (uint32_t ch = 0; ch < ob->n_datas; ch++) {
                ob->datas[ch].chunk->offset = 0;
                ob->datas[ch].chunk->stride = 4;
                ob->datas[ch].chunk->size = n * 4;
            }
        }
        if (i) pw_stream_queue_buffer(in_, i);
        if (o) pw_stream_queue_buffer(out_, o);
    }
    spa_hook hi_{}, ho_{};
};

}  // namespace djyx
