// SPDX-License-Identifier: MIT
// OpenH264 I420-to-Annex-B adapter for the user agent. No display or network I/O.
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <new>

#include <wels/codec_api.h>

namespace {
struct Encoder {
    ISVCEncoder* codec = nullptr;
    int width;
    int height;

    ~Encoder() {
        if (codec)
            WelsDestroySVCEncoder(codec);
    }
};
}

extern "C" void* oe_openh264_create(int width, int height, int bitrate, int fps)
{
    if (width < 320 || width > 3840 || height < 200 || height > 2160 ||
        width % 2 || height % 2 || fps < 1 || fps > 60 || bitrate < 100000 || bitrate > 50000000)
        return nullptr;
    auto* encoder = new (std::nothrow) Encoder{nullptr, width, height};
    if (!encoder)
        return nullptr;
    SEncParamExt params{};
    if (WelsCreateSVCEncoder(&encoder->codec) != 0 || encoder->codec->GetDefaultParams(&params) != 0) {
        delete encoder;
        return nullptr;
    }

    params.iUsageType = SCREEN_CONTENT_REAL_TIME;
    params.iPicWidth = width;
    params.iPicHeight = height;
    params.iTargetBitrate = bitrate;
    params.iRCMode = RC_QUALITY_MODE;
    params.fMaxFrameRate = static_cast<float>(fps);
    params.iTemporalLayerNum = 1;
    params.iSpatialLayerNum = 1;
    params.bEnableFrameSkip = true;
    params.bEnableAdaptiveQuant = false;
    params.bEnableBackgroundDetection = false;
    params.bEnableLongTermReference = false;
    params.iMultipleThreadIdc = 1;
    params.eSpsPpsIdStrategy = CONSTANT_ID;
    auto& layer = params.sSpatialLayers[0];
    layer.iVideoWidth = width;
    layer.iVideoHeight = height;
    layer.fFrameRate = params.fMaxFrameRate;
    layer.iSpatialBitrate = bitrate;
    layer.iMaxSpatialBitrate = bitrate;
    layer.uiProfileIdc = PRO_BASELINE;
    int log_level = WELS_LOG_QUIET;
    encoder->codec->SetOption(ENCODER_OPTION_TRACE_LEVEL, &log_level);
    if (encoder->codec->InitializeExt(&params) != 0) {
        delete encoder;
        return nullptr;
    }
    return encoder;
}

extern "C" void oe_openh264_destroy(void* handle)
{
    delete static_cast<Encoder*>(handle);
}

extern "C" std::size_t oe_openh264_encode(void* handle, const std::uint8_t* image, std::size_t image_size,
                                          std::uint8_t* output, std::size_t capacity)
{
    auto* encoder = static_cast<Encoder*>(handle);
    if (!encoder || !image || !output)
        return 0;
    const auto plane = static_cast<std::size_t>(encoder->width) * encoder->height;
    if (image_size != plane + plane / 2)
        return 0;
    SSourcePicture picture{};
    picture.iPicWidth = encoder->width;
    picture.iPicHeight = encoder->height;
    picture.iColorFormat = videoFormatI420;
    picture.iStride[0] = encoder->width;
    picture.iStride[1] = picture.iStride[2] = encoder->width / 2;
    picture.pData[0] = const_cast<std::uint8_t*>(image);
    picture.pData[1] = picture.pData[0] + plane;
    picture.pData[2] = picture.pData[1] + plane / 4;

    SFrameBSInfo frame{};
    if (encoder->codec->ForceIntraFrame(true) != 0 || encoder->codec->EncodeFrame(&picture, &frame) != 0 ||
        frame.eFrameType != videoFrameTypeIDR || frame.iFrameSizeInBytes <= 0 ||
        static_cast<std::size_t>(frame.iFrameSizeInBytes) > capacity)
        return 0;

    std::size_t used = 0;
    for (int i = 0; i < frame.iLayerNum; ++i) {
        const auto& layer = frame.sLayerInfo[i];
        std::size_t length = 0;
        for (int j = 0; j < layer.iNalCount; ++j) {
            if (layer.pNalLengthInByte[j] <= 0)
                return 0;
            length += layer.pNalLengthInByte[j];
        }
        if (length > capacity - used)
            return 0;
        std::memcpy(output + used, layer.pBsBuf, length);
        used += length;
    }
    return used == static_cast<std::size_t>(frame.iFrameSizeInBytes) ? used : 0;
}
