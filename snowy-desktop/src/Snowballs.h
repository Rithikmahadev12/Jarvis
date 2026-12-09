// Snowballs: scoop snow off the drift into a ball, carry it with the pointer, and stack three for a snowman.
//
// Hold Ctrl and sweep the pointer through the drift to scoop a ball. Keep Ctrl held and the ball follows the
// pointer (and grows as it rolls along the snow); let go and it drops. A ball dropped on a bigger one
// stays on top of it, and three in a stack make a snowman.
#pragma once

#include "Common.h"

#include <d2d1_1.h>

#include <functional>
#include <vector>

class Snowballs {
public:
    struct Input {
        bool valid = false;  // the pointer is on this screen and the drift is on
        bool grab = false;   // Ctrl is held
        float x = 0, y = 0, vx = 0, vy = 0;  // pointer, px and px/s
        float width = 0;     // px
        float groundY = 0;   // px from the top: the line the drift rests on
        float dpi = 1.0f;    // px per DIP
    };
    // surface(x): y of the snow's surface at x. scoop(x0, x1, ceiling): cuts the snow above `ceiling` px over the
    // ground between x0 and x1 and returns the area it removed (px^2).
    using SurfaceFn = std::function<float(float)>;
    using ScoopFn = std::function<float(float, float, float)>;

    void Update(float dt, const Input& in, const SurfaceFn& surface, const ScoopFn& scoop) {
        const float s = std::max(in.dpi, 0.5f);
        const float maxR = 38.0f * s;
        if (!(in.valid && in.grab)) {
            held_ = -1;
            travel_ = 0.0f;
        } else {
            const float speed = std::sqrt(in.vx * in.vx + in.vy * in.vy);
            if (held_ >= static_cast<int>(balls_.size())) held_ = -1;
            if (held_ < 0) {
                int pick = -1;
                float best = 1.0e9f;
                for (size_t i = 0; i < balls_.size(); ++i) {
                    const float dx = balls_[i].x - in.x, dy = balls_[i].y - in.y;
                    const float d = std::sqrt(dx * dx + dy * dy);
                    if (d <= balls_[i].r + 30.0f * s && d < best) {
                        best = d;
                        pick = static_cast<int>(i);
                    }
                }
                if (pick >= 0) {
                    held_ = pick;
                    travel_ = 0.0f;
                } else {
                    const float surf = surface(Clamp(in.x, 0.0f, std::max(in.width - 1.0f, 0.0f)));
                    const float height = in.groundY - surf;
                    if (in.y >= surf - 26.0f * s && in.y <= in.groundY + 4.0f * s && height >= 7.0f * s &&
                        speed > 50.0f * s && balls_.size() < kMaxBalls) {
                        travel_ += speed * dt;
                        if (travel_ >= 60.0f * s) {
                            travel_ = 0.0f;
                            const float ceiling = std::max(0.0f, std::min(in.groundY - in.y, height - 8.0f * s));
                            const float reach = 26.0f * s;
                            const float removed = scoop(in.x - reach, in.x + reach, ceiling);
                            if (removed > 1.0f) {
                                Ball b;
                                b.r = Clamp(std::sqrt(removed / kPi) * 1.3f, 8.0f * s, 24.0f * s);
                                b.x = in.x;
                                b.y = in.y;
                                balls_.push_back(b);
                                held_ = static_cast<int>(balls_.size()) - 1;
                            }
                        }
                    } else {
                        travel_ = std::max(0.0f, travel_ - 120.0f * s * dt);
                    }
                }
            }
            if (held_ >= 0) {
                Ball& b = balls_[static_cast<size_t>(held_)];
                const float k = ApproachFactor(dt, 0.05f);
                b.x += (Clamp(in.x, 0.0f, in.width) - b.x) * k;
                b.y += (in.y - b.y) * k;
                b.vy = 0.0f;
                const float surf = surface(Clamp(b.x, 0.0f, std::max(in.width - 1.0f, 0.0f)));
                // Rolling along the snow gathers more.
                if (b.y + b.r >= surf - 8.0f * s && speed > 30.0f * s)
                    b.r = std::min(maxR, b.r + std::min(speed, 600.0f * s) * dt * 0.035f);
                b.y = std::min(b.y, surf - 0.8f * b.r);
            }
        }

        for (size_t i = 0; i < balls_.size(); ++i) {
            if (static_cast<int>(i) == held_) continue;
            Ball& b = balls_[i];
            b.x = Clamp(b.x, 0.0f, in.width);
            float rest = surface(Clamp(b.x, 0.0f, std::max(in.width - 1.0f, 0.0f))) - 0.8f * b.r;
            const int below = Below(static_cast<int>(i));
            if (below >= 0) {
                const Ball& u = balls_[static_cast<size_t>(below)];
                rest = std::min(rest, u.y - 0.88f * (b.r + u.r));
            }
            if (b.y < rest - 0.5f) {
                b.vy += 1500.0f * s * dt;
                b.y += b.vy * dt;
                if (b.y >= rest) {
                    b.y = rest;
                    b.vy = 0.0f;
                }
            } else if (b.y > rest + 0.5f) {
                b.y -= std::min(b.y - rest, 400.0f * s * dt);
                b.vy = 0.0f;
            } else {
                b.y = rest;
                b.vy = 0.0f;
            }
        }

        // Balls side by side on the ground do not overlap.
        for (size_t i = 0; i < balls_.size(); ++i) {
            for (size_t j = i + 1; j < balls_.size(); ++j) {
                if (static_cast<int>(i) == held_ || static_cast<int>(j) == held_) continue;
                Ball& a = balls_[i];
                Ball& c = balls_[j];
                const float reach = 0.85f * (a.r + c.r);
                const float dx = c.x - a.x;
                if (std::fabs(a.y - c.y) < 0.6f * std::min(a.r, c.r) && std::fabs(dx) < reach) {
                    const float push = 0.5f * (reach - std::fabs(dx));
                    const float dir = dx >= 0.0f ? 1.0f : -1.0f;
                    a.x = Clamp(a.x - dir * push, 0.0f, in.width);
                    c.x = Clamp(c.x + dir * push, 0.0f, in.width);
                }
            }
        }
    }

    void Draw(ID2D1DeviceContext* dc, float dpi) const {
        if (balls_.empty() || !dc) return;
        ID2D1SolidColorBrush* brush = nullptr;
        if (FAILED(dc->CreateSolidColorBrush(D2D1::ColorF(1, 1, 1, 1), &brush)) || !brush) return;
        auto fill = [&](float x, float y, float rx, float ry, D2D1_COLOR_F c) {
            brush->SetColor(c);
            dc->FillEllipse(D2D1::Ellipse(D2D1::Point2F(x, y), rx, ry), brush);
        };
        auto rect = [&](float l, float t, float r, float b, D2D1_COLOR_F c) {
            brush->SetColor(c);
            dc->FillRectangle(D2D1::RectF(l, t, r, b), brush);
        };
        for (size_t i = 0; i < balls_.size(); ++i) {
            const Ball& b = balls_[i];
            fill(b.x + 0.04f * b.r, b.y + 0.06f * b.r, b.r * 1.03f, b.r * 1.03f, D2D1::ColorF(0.58f, 0.67f, 0.82f, 0.55f));
            fill(b.x, b.y, b.r, b.r, D2D1::ColorF(0.93f, 0.96f, 1.0f, 1.0f));
            fill(b.x - 0.22f * b.r, b.y - 0.26f * b.r, 0.62f * b.r, 0.58f * b.r, D2D1::ColorF(1, 1, 1, 0.9f));
        }
        for (size_t i = 0; i < balls_.size(); ++i) {
            const int mid = Below(static_cast<int>(i));
            if (mid < 0) continue;
            const int base = Below(mid);
            if (base < 0 || Below(base) >= 0) continue;
            // i is the head of a snowman: base, middle, head.
            const Ball& head = balls_[i];
            const Ball& body = balls_[static_cast<size_t>(mid)];
            const float h = head.r, m = body.r;
            const D2D1_COLOR_F coal = D2D1::ColorF(0.12f, 0.12f, 0.14f, 1.0f);
            brush->SetColor(D2D1::ColorF(0.38f, 0.24f, 0.10f, 1.0f));
            const float arm = std::max(1.5f * dpi, 0.11f * m);
            dc->DrawLine(D2D1::Point2F(body.x - 0.8f * m, body.y - 0.15f * m),
                         D2D1::Point2F(body.x - 1.9f * m, body.y - 0.95f * m), brush, arm);
            dc->DrawLine(D2D1::Point2F(body.x + 0.8f * m, body.y - 0.15f * m),
                         D2D1::Point2F(body.x + 1.9f * m, body.y - 0.95f * m), brush, arm);
            for (int k = -1; k <= 1; ++k) fill(body.x, body.y + 0.36f * m * static_cast<float>(k), 0.09f * m, 0.09f * m, coal);
            fill(head.x - 0.32f * h, head.y - 0.22f * h, 0.1f * h, 0.1f * h, coal);
            fill(head.x + 0.32f * h, head.y - 0.22f * h, 0.1f * h, 0.1f * h, coal);
            fill(head.x + 0.42f * h, head.y + 0.08f * h, 0.42f * h, 0.1f * h, D2D1::ColorF(0.96f, 0.5f, 0.1f, 1.0f));
            for (int k = -2; k <= 2; ++k)
                fill(head.x + 0.16f * h * static_cast<float>(k), head.y + (0.42f + 0.02f * static_cast<float>(k * k)) * h, 0.045f * h,
                     0.045f * h, coal);
            const D2D1_COLOR_F hat = D2D1::ColorF(0.1f, 0.1f, 0.13f, 1.0f);
            rect(head.x - 0.55f * h, head.y - 1.6f * h, head.x + 0.55f * h, head.y - 0.85f * h, hat);
            rect(head.x - 0.95f * h, head.y - 0.9f * h, head.x + 0.95f * h, head.y - 0.72f * h, hat);
            rect(head.x - 0.55f * h, head.y - 1.08f * h, head.x + 0.55f * h, head.y - 0.92f * h,
                 D2D1::ColorF(0.75f, 0.15f, 0.15f, 1.0f));
        }
        brush->Release();
    }

    void Clear() {
        balls_.clear();
        held_ = -1;
        travel_ = 0.0f;
    }
    bool Empty() const { return balls_.empty(); }
    size_t Count() const { return balls_.size(); }
    // Where ball i is (for tests and tools).
    void At(size_t i, float& x, float& y, float& r) const {
        x = balls_[i].x;
        y = balls_[i].y;
        r = balls_[i].r;
    }

private:
    struct Ball {
        float x = 0, y = 0, r = 0, vy = 0;
    };
    static constexpr size_t kMaxBalls = 9;

    // The ball that holds ball i up (one lower, wide enough under it), or -1.
    int Below(int i) const {
        if (i < 0 || i == held_) return -1;
        const Ball& b = balls_[static_cast<size_t>(i)];
        int found = -1;
        float top = 1.0e9f;
        for (size_t j = 0; j < balls_.size(); ++j) {
            if (static_cast<int>(j) == i || static_cast<int>(j) == held_) continue;
            const Ball& u = balls_[j];
            if (u.y > b.y + 0.25f * b.r && std::fabs(u.x - b.x) <= 0.6f * u.r && u.r >= 0.7f * b.r && u.y < top) {
                top = u.y;
                found = static_cast<int>(j);
            }
        }
        return found;
    }

    std::vector<Ball> balls_;
    int held_ = -1;
    float travel_ = 0.0f;
};
