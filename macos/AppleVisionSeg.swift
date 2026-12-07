import Accelerate
import CoreGraphics
import CoreVideo
import Foundation
import Vision

private final class AppleSegContext {
    let seqHandler = VNSequenceRequestHandler()
    let request: VNGeneratePersonSegmentationRequest

    init() {
        let req = VNGeneratePersonSegmentationRequest()
        req.qualityLevel = .balanced
        req.outputPixelFormat = kCVPixelFormatType_OneComponent8
        self.request = req
    }
}

@_cdecl("avseg_create")
public func avseg_create() -> UnsafeMutableRawPointer? {
    let ctx = AppleSegContext()
    return Unmanaged.passRetained(ctx).toOpaque()
}

@_cdecl("avseg_destroy")
public func avseg_destroy(_ handle: UnsafeMutableRawPointer?) {
    guard let handle = handle else { return }
    Unmanaged<AppleSegContext>.fromOpaque(handle).release()
}

/// Runs Apple Vision person segmentation (ANE/Metal, 512x384 temporal `.balanced`)
/// on a tightly packed BGRA uint8 buffer and writes the mask into `outMask` (uint8, outW x outH).
/// Returns 0 on success, negative error code on failure.
@_cdecl("avseg_segment_bgra")
public func avseg_segment_bgra(
    _ handle: UnsafeMutableRawPointer?,
    _ bgraPtr: UnsafeMutableRawPointer?,
    _ width: Int32,
    _ height: Int32,
    _ bytesPerRow: Int32,
    _ outMask: UnsafeMutablePointer<UInt8>?,
    _ outWidth: Int32,
    _ outHeight: Int32
) -> Int32 {
    guard let handle = handle,
          let bgraPtr = bgraPtr,
          let outMask = outMask,
          width > 0, height > 0, bytesPerRow >= width * 4,
          outWidth > 0, outHeight > 0 else {
        return -1
    }

    let ctx = Unmanaged<AppleSegContext>.fromOpaque(handle).takeUnretainedValue()

    return autoreleasepool {
        var inBuffer: CVPixelBuffer?
        let status = CVPixelBufferCreateWithBytes(
            kCFAllocatorDefault,
            Int(width),
            Int(height),
            kCVPixelFormatType_32BGRA,
            bgraPtr,
            Int(bytesPerRow),
            nil,
            nil,
            nil,
            &inBuffer
        )
        guard status == kCVReturnSuccess, let pixelBuffer = inBuffer else {
            return -2
        }

        do {
            try ctx.seqHandler.perform([ctx.request], on: pixelBuffer)
        } catch {
            return -3
        }

        guard let obs = ctx.request.results?.first as? VNPixelBufferObservation else {
            return -4
        }

        let maskPB = obs.pixelBuffer
        CVPixelBufferLockBaseAddress(maskPB, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(maskPB, .readOnly) }

        guard let srcBase = CVPixelBufferGetBaseAddress(maskPB) else {
            return -5
        }

        let srcW = CVPixelBufferGetWidth(maskPB)
        let srcH = CVPixelBufferGetHeight(maskPB)
        let srcStride = CVPixelBufferGetBytesPerRow(maskPB)
        let dstW = Int(outWidth)
        let dstH = Int(outHeight)

        if srcW == dstW && srcH == dstH {
            if srcStride == dstW {
                memcpy(outMask, srcBase, dstW * dstH)
            } else {
                for row in 0..<dstH {
                    memcpy(
                        outMask.advanced(by: row * dstW),
                        srcBase.advanced(by: row * srcStride),
                        dstW
                    )
                }
            }
            return 0
        }

        var srcImg = vImage_Buffer(
            data: srcBase,
            height: vImagePixelCount(srcH),
            width: vImagePixelCount(srcW),
            rowBytes: srcStride
        )
        var dstImg = vImage_Buffer(
            data: outMask,
            height: vImagePixelCount(dstH),
            width: vImagePixelCount(dstW),
            rowBytes: dstW
        )
        let scaleErr = vImageScale_Planar8(&srcImg, &dstImg, nil, vImage_Flags(kvImageNoFlags))
        return scaleErr == kvImageNoError ? 0 : -6
    }
}

// MARK: - Native Apple Vision Hand Pose Detector (ANE, resolves pressed Namaste palms separately!)

private final class AppleHandContext {
    let jointOrder: [VNHumanHandPoseObservation.JointName] = [
        .wrist,
        .thumbCMC, .thumbMP, .thumbIP, .thumbTip,
        .indexMCP, .indexPIP, .indexDIP, .indexTip,
        .middleMCP, .middlePIP, .middleDIP, .middleTip,
        .ringMCP, .ringPIP, .ringDIP, .ringTip,
        .littleMCP, .littlePIP, .littleDIP, .littleTip,
    ]
}

@_cdecl("avhand_create")
public func avhand_create() -> UnsafeMutableRawPointer? {
    let ctx = AppleHandContext()
    return Unmanaged.passRetained(ctx).toOpaque()
}

@_cdecl("avhand_destroy")
public func avhand_destroy(_ handle: UnsafeMutableRawPointer?) {
    guard let handle = handle else { return }
    Unmanaged<AppleHandContext>.fromOpaque(handle).release()
}

/// Runs Apple Vision VNDetectHumanHandPoseRequest (fresh per-frame ANE detection, ~6ms)
/// on a tightly packed BGRA uint8 buffer.
/// Writes up to `maxHands` hands into `outPts` as 21 * 3 floats per hand: (x, y_top_down, confidence)
/// in MediaPipe 21-landmark index order, and writes chirality into `outChirality` (1=Left, 2=Right, 0=Unknown).
/// Returns number of hands detected (>= 0) on success, or negative error code on failure.
@_cdecl("avhand_detect_bgra")
public func avhand_detect_bgra(
    _ handle: UnsafeMutableRawPointer?,
    _ bgraPtr: UnsafeMutableRawPointer?,
    _ width: Int32,
    _ height: Int32,
    _ bytesPerRow: Int32,
    _ outPts: UnsafeMutablePointer<Float>?,
    _ outChirality: UnsafeMutablePointer<Int32>?,
    _ maxHands: Int32
) -> Int32 {
    guard let handle = handle,
          let bgraPtr = bgraPtr,
          let outPts = outPts,
          let outChirality = outChirality,
          width > 0, height > 0, bytesPerRow >= width * 4,
          maxHands > 0 else {
        return -1
    }

    let ctx = Unmanaged<AppleHandContext>.fromOpaque(handle).takeUnretainedValue()
    let cap = min(Int(maxHands), 4)

    return autoreleasepool {
        var inBuffer: CVPixelBuffer?
        let status = CVPixelBufferCreateWithBytes(
            kCFAllocatorDefault,
            Int(width),
            Int(height),
            kCVPixelFormatType_32BGRA,
            bgraPtr,
            Int(bytesPerRow),
            nil,
            nil,
            nil,
            &inBuffer
        )
        guard status == kCVReturnSuccess, let pixelBuffer = inBuffer else {
            return -2
        }

        let req = VNDetectHumanHandPoseRequest()
        req.maximumHandCount = cap
        let handler = VNImageRequestHandler(cvPixelBuffer: pixelBuffer, options: [:])
        do {
            try handler.perform([req])
        } catch {
            return -3
        }

        let results = req.results ?? []
        let count = min(results.count, cap)
        for h in 0..<count {
            let obs = results[h]
            switch obs.chirality {
            case .left: outChirality[h] = 1
            case .right: outChirality[h] = 2
            default: outChirality[h] = 0
            }

            let base = h * 21 * 3
            for (jIdx, joint) in ctx.jointOrder.enumerated() {
                let off = base + jIdx * 3
                if let p = try? obs.recognizedPoint(joint), p.confidence > 0.001 {
                    outPts[off] = Float(p.location.x)
                    outPts[off + 1] = Float(1.0 - p.location.y)
                    outPts[off + 2] = p.confidence
                } else {
                    outPts[off] = 0.0
                    outPts[off + 1] = 0.0
                    outPts[off + 2] = 0.0
                }
            }
        }
        return Int32(count)
    }
}
