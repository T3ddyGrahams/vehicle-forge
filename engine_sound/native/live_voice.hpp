// SPDX-License-Identifier: GPL-3.0-only
// In-process playback interface to the existing Vehicle Forge engine model.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>

namespace vf_engine {
constexpr std::size_t frames = 480;  // 10 ms at 48 kHz
using Block = std::array<float, 2 * frames>;

// This is the numerical part of engine_sound.stream. The launcher supplies
// identity, version and integrity separately; none of those fields changes DSP.
struct Preset {
    double idle, source_idle, source_red;
    double crank, flare, flare_seconds, catch_seconds;
    double shift_ms, cut, blip, blip_ms, limiter_hz, limiter_depth, limiter_drop, torque;
    std::array<double, 151> physics;
};
static_assert(sizeof(Preset) == 166 * sizeof(double));
[[nodiscard]] bool valid(const Preset& preset) noexcept;

struct Reading {
    std::uint32_t time_ms = 0;
    float rpm = 0, speed_mps = 0, throttle = -1, brake = 0;
    float right = 0, forward = 0, height = 0, yaw = 0;
    bool running = false, interior = false;
};

// One instance per vehicle, owned entirely by the output worker. There are
// no game calls, shared native pointers or file accesses on this thread.
class Voice {
public:
    explicit Voice(const Preset& preset);
    ~Voice();
    Voice(const Voice&) = delete;
    Voice& operator=(const Voice&) = delete;
    // Returns false if the voice was fully silent or the reading was invalid.
    bool render(const Reading& reading, Block& output);
    double output_rpm() const noexcept;
    double throttle() const noexcept;
private:
    struct State;
    std::unique_ptr<State> state_;
};
} // namespace vf_engine
