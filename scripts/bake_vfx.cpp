// Studio-grade 3D volumetric raymarched VFX baker for VanishCam.
// Supports two styles via CLI:
//   bake_vfx <out.bin> [poof|vortex]
//
// - "poof"   (default): 54 frames @ 512x512 premultiplied BGRA.
//   Snappy, lush multi-lobe 3D cumulus magician smoke poof that pops radially
//   across head & shoulders, hides the subject cleanly at peak cloud, and drifts
//   softly upward into silky fading mist (zero spiraling/tornado streaks).
// - "vortex": 48 frames @ 512x512 premultiplied BGRA.
//   Classic swirling 3D volumetric dust devil funnel.

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

struct vec3 {
    float x, y, z;
    vec3() : x(0), y(0), z(0) {}
    vec3(float a, float b, float c) : x(a), y(b), z(c) {}
    vec3 operator+(const vec3& o) const { return {x + o.x, y + o.y, z + o.z}; }
    vec3 operator-(const vec3& o) const { return {x - o.x, y - o.y, z - o.z}; }
    vec3 operator*(float s) const { return {x * s, y * s, z * s}; }
    vec3 operator*(const vec3& o) const { return {x * o.x, y * o.y, z * o.z}; }
};

static inline float dot(const vec3& a, const vec3& b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static inline float length(const vec3& a) { return std::sqrt(dot(a, a)); }
static inline vec3 normalize(const vec3& a) {
    float l = length(a);
    return l > 1e-6f ? a * (1.0f / l) : vec3(0, 1, 0);
}
static inline float clampf(float v, float lo, float hi) { return std::max(lo, std::min(hi, v)); }
static inline float lerpf(float a, float b, float t) { return a + (b - a) * t; }
static inline vec3 lerp3(const vec3& a, const vec3& b, float t) {
    return {lerpf(a.x, b.x, t), lerpf(a.y, b.y, t), lerpf(a.z, b.z, t)};
}
static inline float smoothstep(float e0, float e1, float x) {
    float t = clampf((x - e0) / (e1 - e0), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

static inline uint32_t ih3(int32_t x, int32_t y, int32_t z) {
    uint32_t h = static_cast<uint32_t>(x) * 374761393u
               + static_cast<uint32_t>(y) * 668265263u
               + static_cast<uint32_t>(z) * 2147483647u;
    h = (h ^ (h >> 13)) * 1274126177u;
    return h ^ (h >> 16);
}

static inline float hash31(int32_t x, int32_t y, int32_t z) {
    return static_cast<float>(ih3(x, y, z) & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

static inline vec3 hash33(int32_t x, int32_t y, int32_t z) {
    uint32_t h1 = ih3(x, y, z);
    uint32_t h2 = ih3(x + 19, y - 37, z + 71);
    uint32_t h3 = ih3(x - 53, y + 97, z - 13);
    return {
        static_cast<float>(h1 & 0xFFFFu) * (1.0f / 65536.0f),
        static_cast<float>(h2 & 0xFFFFu) * (1.0f / 65536.0f),
        static_cast<float>(h3 & 0xFFFFu) * (1.0f / 65536.0f)
    };
}

static inline float noise3D(const vec3& p) {
    int32_t ix = static_cast<int32_t>(std::floor(p.x));
    int32_t iy = static_cast<int32_t>(std::floor(p.y));
    int32_t iz = static_cast<int32_t>(std::floor(p.z));
    float fx = p.x - ix;
    float fy = p.y - iy;
    float fz = p.z - iz;
    float ux = fx * fx * fx * (fx * (fx * 6.0f - 15.0f) + 10.0f);
    float uy = fy * fy * fy * (fy * (fy * 6.0f - 15.0f) + 10.0f);
    float uz = fz * fz * fz * (fz * (fz * 6.0f - 15.0f) + 10.0f);

    float x00 = lerpf(hash31(ix, iy, iz), hash31(ix + 1, iy, iz), ux);
    float x10 = lerpf(hash31(ix, iy + 1, iz), hash31(ix + 1, iy + 1, iz), ux);
    float x01 = lerpf(hash31(ix, iy, iz + 1), hash31(ix + 1, iy, iz + 1), ux);
    float x11 = lerpf(hash31(ix, iy + 1, iz + 1), hash31(ix + 1, iy + 1, iz + 1), ux);
    return lerpf(lerpf(x00, x10, uy), lerpf(x01, x11, uy), uz);
}

static inline float worleyBillow3D(const vec3& p) {
    int32_t ix = static_cast<int32_t>(std::floor(p.x));
    int32_t iy = static_cast<int32_t>(std::floor(p.y));
    int32_t iz = static_cast<int32_t>(std::floor(p.z));
    float fx = p.x - ix;
    float fy = p.y - iy;
    float fz = p.z - iz;
    float minD2 = 4.0f;
    for (int dz = -1; dz <= 1; ++dz) {
        for (int dy = -1; dy <= 1; ++dy) {
            for (int dx = -1; dx <= 1; ++dx) {
                vec3 rnd = hash33(ix + dx, iy + dy, iz + dz);
                float rx = dx + rnd.x - fx;
                float ry = dy + rnd.y - fy;
                float rz = dz + rnd.z - fz;
                float d2 = rx * rx + ry * ry + rz * rz;
                if (d2 < minD2) minD2 = d2;
            }
        }
    }
    return clampf(1.0f - std::sqrt(minD2), 0.0f, 1.0f);
}

static inline vec3 rotOctave(const vec3& p) {
    return {
        0.00f * p.x + 0.80f * p.y + 0.60f * p.z,
       -0.80f * p.x + 0.36f * p.y - 0.48f * p.z,
       -0.60f * p.x - 0.48f * p.y + 0.64f * p.z
    };
}

static inline float fbm3D(vec3 p, int octaves) {
    float sum = 0.0f;
    float amp = 0.54f;
    for (int i = 0; i < octaves; ++i) {
        sum += amp * noise3D(p);
        p = rotOctave(p) * 2.08f + vec3(11.3f, -6.7f, 4.9f);
        amp *= 0.50f;
    }
    return sum;
}

// Smooth polynomial union for organic soft cumulus puffs
static inline float smin(float a, float b, float k) {
    float h = clampf(0.5f + 0.5f * (b - a) / k, 0.0f, 1.0f);
    return lerpf(b, a, h) - k * h * (1.0f - h);
}

// ============================================================================
// STYLE 1: CINEMA POP-UP SMOKE POOF (Default — Stage Magician / Airy Cumulus)
// ============================================================================
struct PuffLobe {
    vec3 dir;     // radial burst direction
    float travel; // radial travel distance during pop + drift
    float radius; // base puff radius
    float lift;   // upward thermal drift
    float phase;  // subtle stagger
};

static const PuffLobe kPoofLobes[] = {
    // Central core billows covering chest & face completely at peak
    {{ 0.00f,  0.05f,  0.08f}, 0.05f, 0.52f, 0.18f, 0.00f},
    {{ 0.02f,  0.54f,  0.04f}, 0.42f, 0.44f, 0.32f, 0.00f}, // top head crown
    {{-0.58f,  0.44f,  0.10f}, 0.56f, 0.38f, 0.30f, 0.01f}, // upper left
    {{ 0.60f,  0.42f, -0.10f}, 0.56f, 0.38f, 0.28f, 0.01f}, // upper right
    {{-0.88f,  0.02f,  0.06f}, 0.68f, 0.42f, 0.20f, 0.01f}, // mid-left shoulder
    {{ 0.88f,  0.04f, -0.06f}, 0.68f, 0.42f, 0.22f, 0.01f}, // mid-right shoulder
    {{-0.84f, -0.44f,  0.12f}, 0.66f, 0.44f, 0.14f, 0.02f}, // lower-left arm
    {{ 0.84f, -0.42f,  0.08f}, 0.66f, 0.44f, 0.16f, 0.02f}, // lower-right arm
    {{-0.34f, -0.58f,  0.18f}, 0.50f, 0.42f, 0.12f, 0.02f}, // bottom-left chest
    {{ 0.36f, -0.56f,  0.16f}, 0.50f, 0.42f, 0.12f, 0.02f}, // bottom-right chest
    // Outer secondary wispy burst puffs that separate & drift cleanly as cloud breaks apart
    {{-0.32f,  0.76f, -0.14f}, 0.64f, 0.30f, 0.38f, 0.03f},
    {{ 0.34f,  0.74f,  0.14f}, 0.64f, 0.30f, 0.36f, 0.03f},
    {{-1.05f, -0.18f, -0.12f}, 0.82f, 0.32f, 0.24f, 0.04f},
    {{ 1.05f, -0.16f,  0.14f}, 0.82f, 0.32f, 0.24f, 0.04f},
};
static constexpr int kNumPoofLobes = sizeof(kPoofLobes) / sizeof(kPoofLobes[0]);

static inline float samplePoofDensity(const vec3& p, float t, bool highDetail, float& outTint) {
    if (t <= 0.002f || t >= 0.992f) {
        outTint = 0.7f;
        return 0.0f;
    }

    // Ultra-snappy burst (0 -> 0.18), solid peak engulf (0.16 -> 0.30), airy break-apart & drift (0.30 -> 1.0)
    float uPop = clampf(t / 0.24f, 0.0f, 1.0f);
    float popEase = 1.0f - std::pow(1.0f - uPop, 3.6f);
    float drift = smoothstep(0.20f, 1.00f, t);
    float fadeOut = smoothstep(0.24f, 0.96f, t);
    float appear = smoothstep(0.00f, 0.08f, t);
    float peakCover = std::exp(-std::pow((t - 0.21f) / 0.14f, 2.0f));

    // Gentle upward thermal buoyancy
    vec3 pRise = p - vec3(0.0f, 0.04f * popEase + 0.24f * drift, 0.0f);

    float maxBound = 0.82f + 0.85f * popEase + 0.45f * drift;
    if (dot(pRise, pRise) > maxBound * maxBound) {
        outTint = 0.7f;
        return 0.0f;
    }

    // Distinct billowing lobes that expand outward & break apart into separate drifting puffs!
    float dMin = 10.0f;
    float blendK = lerpf(0.14f, 0.05f, drift); // crisp distinct puffs as cloud separates
    for (int i = 0; i < kNumPoofLobes; ++i) {
        const auto& L = kPoofLobes[i];
        float lt = clampf((t - L.phase) / (1.0f - L.phase), 0.0f, 1.0f);
        float lPop = 1.0f - std::pow(1.0f - clampf(lt / 0.22f, 0.0f, 1.0f), 3.4f);
        // Outward expansion accelerates separation after peak so puffs split into airy clouds
        float travelDist = L.travel * (0.28f + 0.74f * lPop + 0.58f * drift);
        vec3 center = L.dir * travelDist + vec3(0.0f, L.lift * drift, 0.0f);
        float rad = L.radius * (0.48f + 0.66f * lPop + 0.22f * drift) * (1.0f - 0.16f * fadeOut);
        float d = length(pRise - center) - rad;
        dMin = (i == 0) ? d : smin(dMin, d, blendK);
    }

    // Subtle radial shockwave vapor ring on burst (gives that unmistakable magician "POOF!" snap)
    float rXY = std::sqrt(pRise.x * pRise.x + pRise.y * pRise.y);
    float ringR = 0.42f + 0.98f * popEase + 0.28f * drift;
    float ringDist = std::sqrt(std::pow(rXY - ringR, 2.0f) + pRise.z * pRise.z * 2.2f);
    float ringFade = std::exp(-std::pow((t - 0.22f) / 0.18f, 2.0f)) * appear;
    float ringContrib = (1.0f - smoothstep(0.0f, 0.26f, ringDist)) * ringFade * 0.42f;

    if (dMin > 0.46f && ringContrib <= 0.005f) {
        outTint = 0.7f;
        return 0.0f;
    }

    // Multi-scale turbulent curl-warped cloud texture that blooms radially outward with the smoke
    float advScale = 1.0f / (0.62f + 0.58f * popEase + 0.34f * drift);
    vec3 q = pRise * advScale - vec3(0.0f, t * 0.55f, 0.0f);

    float billow = worleyBillow3D(q * 2.45f + vec3(1.7f, -0.6f, 2.3f));
    float w1 = fbm3D(q * 2.65f + vec3(-2.3f, -t * 0.95f, 3.1f), 3);
    float w2 = fbm3D(q * 2.65f + vec3(4.1f, -t * 0.78f, -2.7f), 3);
    vec3 warped = q * 3.85f + vec3(w1 - 0.5f, (w2 - 0.5f) * 0.95f, 0.5f - w1) * 1.85f;
    float fbmFine = fbm3D(warped, highDetail ? 5 : 3);

    // Deep sculptural cauliflower & wispy edge carving (kills the marshmallow look completely!)
    float turb = billow * 0.52f + fbmFine * 0.48f;
    float disp = (turb - 0.36f) * (0.58f + 0.26f * drift);
    float sdf = dMin - disp;

    // Soft, wide feathered vapor boundary for authentic airy wispy smoke edges
    float shell = 1.0f - smoothstep(-0.34f, 0.26f, sdf);
    if (shell <= 1e-4f && ringContrib <= 1e-4f) {
        outTint = 0.7f;
        return 0.0f;
    }

    // Sculpted wispy internal structure + solid opaque peak core + radial burst ring
    float wispField = shell * (0.26f + 0.42f * billow + 0.62f * fbmFine);
    float coreCover = (1.0f - smoothstep(-0.18f, 0.28f, dMin)) * peakCover * 0.62f;
    float field = wispField + coreCover + ringContrib * (0.35f + 0.65f * fbmFine);

    // Smooth progressive vapor thinning: dense at t=0.18..0.30, translucent wisps by t=0.55..0.85, gone at 0.98
    float erode = 0.22f + 0.68f * std::pow(fadeOut, 1.05f);
    float raw = std::max(0.0f, field - erode);
    float densityScale = lerpf(8.8f, 2.2f, smoothstep(0.28f, 0.88f, t));
    float env = appear * (1.0f - smoothstep(0.76f, 0.98f, t));
    float dens = std::pow(raw, 1.15f) * (densityScale * env);

    outTint = clampf(0.35f + 0.45f * fbmFine + 0.22f * clampf((p.y + 0.9f) / 1.8f, 0.0f, 1.0f), 0.0f, 1.0f);
    return dens;
}

// ============================================================================
// STYLE 2: CLASSIC 3D VOLUMETRIC DUST DEVIL (Optional)
// ============================================================================
static inline float sampleVortexDensity(const vec3& p, float t, bool highDetail, float& outTint) {
    float grow = smoothstep(0.00f, 0.16f, t);
    float peakBurst = std::exp(-std::pow((t - 0.27f) / 0.21f, 2.0f));
    float dissipate = smoothstep(0.42f, 0.99f, t);
    float lift = smoothstep(0.36f, 1.00f, t) * 0.44f;

    float yShifted = p.y - lift;
    float u = (yShifted + 1.05f) / 2.10f;
    if (u < -0.10f || u > 1.15f) {
        outTint = 0.5f;
        return 0.0f;
    }

    float uC = clampf(u, 0.0f, 1.0f);
    float sway = (0.04f + 0.06f * uC) * (1.0f - 0.35f * dissipate);
    float cx = sway * std::sin(uC * 4.6f - t * 11.0f);
    float cz = sway * std::cos(uC * 4.1f - t * 10.2f);
    float dx = p.x - cx;
    float dz = p.z - cz;
    float r = std::sqrt(dx * dx + dz * dz);

    float funnelR = (0.14f + 0.48f * std::pow(uC, 0.80f)) * (0.72f + 0.36f * grow);
    float wideBurstR = 0.56f * peakBurst * std::exp(-std::pow((uC - 0.42f) / 0.36f, 2.0f));
    float baseCollarR = 0.36f * (1.0f - 0.7f * dissipate) * std::exp(-std::pow((uC - 0.14f) / 0.18f, 2.0f));
    float spread = 1.0f + 0.42f * dissipate;
    float targetR = (funnelR + wideBurstR + baseCollarR) * spread;

    if (r > targetR * 1.85f) {
        outTint = 0.5f;
        return 0.0f;
    }

    float reach = smoothstep(0.0f, 0.18f, t) * 1.25f;
    float vertMask = smoothstep(-0.02f, 0.08f, u)
                   * (1.0f - smoothstep(0.78f, 1.04f, u))
                   * (1.0f - smoothstep(reach - 0.22f, reach + 0.05f, u));
    if (vertMask <= 1e-4f) {
        outTint = 0.5f;
        return 0.0f;
    }

    float twist = uC * 6.2f - t * 16.5f + 1.25f / (r + 0.26f);
    float c = std::cos(twist);
    float s = std::sin(twist);
    vec3 q = {dx * c - dz * s, yShifted - t * 2.75f, dx * s + dz * c};

    float billow = worleyBillow3D(q * 2.05f + vec3(0.0f, -t * 1.1f, 0.0f));
    vec3 pFine = q * 3.55f;
    float w1 = fbm3D(pFine * 0.52f + vec3(2.7f, -t * 1.8f, -1.9f), 3);
    float w2 = fbm3D(pFine * 0.52f + vec3(-3.8f, -t * 1.5f, 4.8f), 3);
    vec3 warped = pFine + vec3(w1 - 0.5f, (w2 - 0.5f) * 0.75f, 0.5f - w1) * 1.95f;
    float fbmFine = fbm3D(warped, highDetail ? 5 : 3);

    float turbEdge = (billow * 0.56f + fbmFine * 0.44f - 0.34f) * 0.80f;
    float effR = r - turbEdge * targetR;
    float coreMask = 1.0f - smoothstep(targetR * 0.18f, targetR * 1.12f, effR);

    float angle = std::atan2(dz, dx);
    float ribbonWave = std::pow(0.5f + 0.5f * std::sin(angle * 3.0f + uC * 15.0f - t * 25.0f + fbmFine * 4.2f), 2.2f);
    float ribbonBand = std::exp(-std::pow((r - targetR * 0.94f) / (targetR * 0.30f), 2.0f)) * ribbonWave * fbmFine;

    float innerSolid = (1.0f - smoothstep(0.0f, targetR * 0.68f, r)) * peakBurst * 0.42f;
    float field = (coreMask * (0.48f * billow + 0.68f * fbmFine) + innerSolid + ribbonBand * 0.48f) * vertMask;

    float erosion = 0.23f + 0.52f * dissipate + 0.08f * (1.0f - coreMask);
    float raw = std::max(0.0f, field - erosion);
    float dens = std::pow(raw, 1.12f) * (10.5f * grow * (1.0f - 0.20f * dissipate));

    outTint = clampf(0.25f + 0.55f * uC + 0.25f * fbmFine, 0.0f, 1.0f);
    return dens;
}

static inline float henyeyGreenstein(float cosTheta, float g) {
    float g2 = g * g;
    float denom = 1.0f + g2 - 2.0f * g * cosTheta;
    return (1.0f - g2) / (4.0f * 3.14159265f * denom * std::sqrt(std::max(1e-4f, denom)));
}

static void renderFrame(int frameIdx, int totalFrames, int W, int H, bool isPoof, uint8_t* outBGRA) {
    float t = static_cast<float>(frameIdx) / static_cast<float>(std::max(1, totalFrames - 1));
    const vec3 camPos(0.0f, 0.04f, isPoof ? 2.52f : 2.48f);
    const vec3 lightDir = normalize(vec3(-0.52f, 0.80f, 0.56f));
    const vec3 rimDir = normalize(vec3(0.65f, 0.48f, -0.32f));

    // Bright pearl-white photographic studio smoke lighting with crisp 3D cloud-fold shading
    const vec3 sunCol = isPoof ? vec3(1.30f, 1.28f, 1.25f) : vec3(1.24f, 1.21f, 1.16f);
    const vec3 rimCol = isPoof ? vec3(0.76f, 0.79f, 0.85f) : vec3(0.68f, 0.71f, 0.76f);
    const vec3 ambTop = isPoof ? vec3(0.84f, 0.87f, 0.92f) : vec3(0.76f, 0.78f, 0.82f);
    const vec3 ambBot = isPoof ? vec3(0.38f, 0.41f, 0.47f) : vec3(0.36f, 0.37f, 0.40f);
    const vec3 baseAlbedo = isPoof ? vec3(0.93f, 0.94f, 0.96f) : vec3(0.92f, 0.90f, 0.86f);
    const vec3 highAlbedo = vec3(0.99f, 0.99f, 1.00f);

    const float fovScale = 0.84f;
    const float boundR = isPoof ? 1.92f : 1.68f;
    const int steps = 64;
    const int shadowSteps = 6;

    for (int py = 0; py < H; ++py) {
        float ny = 1.0f - 2.0f * (py + 0.5f) / H;
        for (int px = 0; px < W; ++px) {
            float nx = 2.0f * (px + 0.5f) / W - 1.0f;
            vec3 rd = normalize(vec3(nx * fovScale, ny * fovScale, -1.0f));

            float b = dot(camPos, rd);
            float c = dot(camPos, camPos) - boundR * boundR;
            float disc = b * b - c;
            if (disc <= 0.0f) {
                int idx = (py * W + px) * 4;
                outBGRA[idx + 0] = 0;
                outBGRA[idx + 1] = 0;
                outBGRA[idx + 2] = 0;
                outBGRA[idx + 3] = 0;
                continue;
            }
            float sq = std::sqrt(disc);
            float tNear = std::max(0.05f, -b - sq);
            float tFar = -b + sq;
            float stepLen = (tFar - tNear) / steps;

            float jitter = hash31(px, py, frameIdx * 37 + 11);
            float rayT = tNear + jitter * stepLen;

            float phaseFwd = 0.42f + 2.4f * henyeyGreenstein(dot(rd, lightDir), 0.36f);
            float phaseRim = 0.28f + 1.7f * henyeyGreenstein(dot(rd, rimDir), 0.42f);

            vec3 accumRGB(0, 0, 0);
            float transmittance = 1.0f;

            for (int s = 0; s < steps; ++s) {
                if (transmittance < 0.008f) break;
                vec3 pos = camPos + rd * rayT;
                float hTint = 0.5f;
                float dens = isPoof
                    ? samplePoofDensity(pos, t, true, hTint)
                    : sampleVortexDensity(pos, t, true, hTint);

                if (dens > 0.005f) {
                    float tauLight = 0.0f;
                    float shStep = 0.12f;
                    float dummy = 0.0f;
                    for (int k = 1; k <= shadowSteps; ++k) {
                        vec3 spos = pos + lightDir * (k * shStep);
                        float sd = isPoof
                            ? samplePoofDensity(spos, t, false, dummy)
                            : sampleVortexDensity(spos, t, false, dummy);
                        tauLight += sd * shStep;
                        if (tauLight > 2.6f) break;
                    }
                    // Crisp multi-scattering cloud lighting (keeps billows sculpted & luminous)
                    float beer = std::exp(-tauLight * (isPoof ? 1.68f : 1.55f));
                    float multi = (isPoof ? 0.34f : 0.36f) * std::exp(-tauLight * 0.35f);
                    float powder = 0.54f + 0.46f * (1.0f - std::exp(-dens * 1.9f));
                    float direct = (beer * powder + multi) * phaseFwd;

                    float hMix = clampf((pos.y + 0.95f) / 1.9f, 0.0f, 1.0f);
                    vec3 ambient = lerp3(ambBot, ambTop, hMix);
                    float rim = std::exp(-dens * 0.80f) * phaseRim * 0.36f;

                    vec3 albedo = lerp3(baseAlbedo, highAlbedo, hTint);
                    vec3 lit = albedo * (sunCol * direct * 0.78f + rimCol * rim + ambient * 0.76f);

                    float stepA = 1.0f - std::exp(-dens * stepLen * 1.95f);
                    float w = transmittance * stepA;
                    accumRGB = accumRGB + lit * w;
                    transmittance *= (1.0f - stepA);
                }
                rayT += stepLen;
            }

            float alpha = clampf(1.0f - transmittance, 0.0f, 1.0f);
            float edgeDist = std::sqrt(nx * nx + ny * ny);
            float borderFade = 1.0f - smoothstep(0.75f, 0.98f, edgeDist);
            alpha *= borderFade;
            accumRGB = accumRGB * borderFade;

            auto tonemap = [](float v) -> uint8_t {
                float m = v / (1.0f + 0.25f * v);
                m = std::pow(clampf(m, 0.0f, 1.0f), 0.93f);
                return static_cast<uint8_t>(clampf(m * 255.0f + 0.5f, 0.0f, 255.0f));
            };

            int idx = (py * W + px) * 4;
            uint8_t a8 = static_cast<uint8_t>(clampf(alpha * 255.0f + 0.5f, 0.0f, 255.0f));
            uint8_t r8 = std::min(a8, tonemap(accumRGB.x));
            uint8_t g8 = std::min(a8, tonemap(accumRGB.y));
            uint8_t b8 = std::min(a8, tonemap(accumRGB.z));
            outBGRA[idx + 0] = b8;
            outBGRA[idx + 1] = g8;
            outBGRA[idx + 2] = r8;
            outBGRA[idx + 3] = a8;
        }
    }
}

int main(int argc, char** argv) {
    const char* outPath = (argc > 1) ? argv[1] : "smoke_poof_3d.bin";
    std::string style = (argc > 2) ? std::string(argv[2]) : "poof";
    bool isPoof = (style != "vortex");

    const int N = isPoof ? 54 : 48;
    const int W = 512;
    const int H = 512;

    std::vector<uint8_t> buffer(static_cast<size_t>(N) * W * H * 4);
    unsigned int threads = std::max(1u, std::thread::hardware_concurrency());
    std::vector<std::thread> workers;
    std::atomic<int> nextFrame{0};

    for (unsigned int tid = 0; tid < threads; ++tid) {
        workers.emplace_back([&]() {
            while (true) {
                int f = nextFrame.fetch_add(1);
                if (f >= N) break;
                renderFrame(f, N, W, H, isPoof, buffer.data() + static_cast<size_t>(f) * W * H * 4);
            }
        });
    }
    for (auto& th : workers) th.join();

    std::ofstream ofs(outPath, std::ios::binary);
    if (!ofs) {
        std::cerr << "Failed to open output: " << outPath << "\n";
        return 1;
    }
    int32_t header[3] = {N, W, H};
    ofs.write(reinterpret_cast<const char*>(header), sizeof(header));
    ofs.write(reinterpret_cast<const char*>(buffer.data()), static_cast<std::streamsize>(buffer.size()));
    std::cout << "Baked " << N << " frames of " << W << "x" << H
              << " (" << (isPoof ? "poof" : "vortex") << ") -> " << outPath << "\n";
    return 0;
}
