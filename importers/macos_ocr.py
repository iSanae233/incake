"""Offline Vision text recognition adapted to the screenshot parser's pixels."""
import math


def _frameworks():
    from importers.ocr_amounts import OcrUnavailable
    try:
        import objc
        import Foundation
        import Quartz
        import Vision
    except ImportError:
        raise OcrUnavailable("这台 Mac 缺少截图识别组件，请更新应用后重新识别。",
                             log="macOS Vision bridge unavailable") from None
    return objc, Foundation, Quartz, Vision


def _request(vision, lang):
    from importers.ocr_amounts import OcrUnavailable
    request = vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(False)
    request.setMinimumTextHeight_(0.0)
    languages, failure = request.supportedRecognitionLanguagesAndReturnError_(None)
    if failure is not None:
        raise OcrUnavailable("系统文字识别暂不可用，请重新打开应用后重试。",
                             log=f"Vision language query {failure.code()}")
    chinese = "zh-Hant" if lang.lower().startswith("zh-hant") else "zh-Hans"
    other = "zh-Hans" if chinese == "zh-Hant" else "zh-Hant"
    chosen = [value for value in (chinese, other, "en-US") if value in languages]
    if not any(value.startswith("zh-") for value in chosen):
        raise OcrUnavailable("系统尚不能识别中文截图，请检查 macOS 的中文语言设置。",
                             log="Vision Chinese recognition unavailable")
    request.setRecognitionLanguages_(chosen)
    return request


def recognition_identity(lang):
    objc, foundation, _, vision = _frameworks()
    with objc.autorelease_pool():
        request = _request(vision, lang)
        return ["Apple Vision", str(foundation.NSProcessInfo.processInfo().operatingSystemVersionString()),
                int(request.revision()), list(request.recognitionLanguages())]


def probe(lang):
    objc, _, _, vision = _frameworks()
    with objc.autorelease_pool():
        _request(vision, lang)


def _resize(quartz, image, scale):
    width = quartz.CGImageGetWidth(image)
    height = quartz.CGImageGetHeight(image)
    width, height = max(1, int(width * scale)), max(1, int(height * scale))
    context = quartz.CGBitmapContextCreate(
        None, width, height, 8, width * 4, quartz.CGColorSpaceCreateDeviceRGB(),
        quartz.kCGImageAlphaPremultipliedLast)
    if context is None:
        raise ValueError("image scaling failed")
    quartz.CGContextSetInterpolationQuality(context, quartz.kCGInterpolationHigh)
    quartz.CGContextDrawImage(context, ((0, 0), (width, height)), image)
    return quartz.CGBitmapContextCreateImage(context)


def _lines(image, lang, *, width, height):
    from importers.ocr_amounts import Line, OcrUnavailable
    objc, _, _, vision = _frameworks()
    with objc.autorelease_pool():
        request = _request(vision, lang)
        handler = vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None)
        ok, failure = handler.performRequests_error_([request], None)
        if not ok or failure is not None:
            raise OcrUnavailable("系统文字识别未完成，请重新识别这张截图。",
                                 log=f"Vision request {failure.code() if failure else 'failed'}")
        lines = []
        for observation in request.results() or ():
            candidates = observation.topCandidates_(1)
            if not candidates:
                continue
            box = observation.boundingBox()
            # Vision uses lower-left normalized coordinates. All existing
            # layout and amount-verification code uses original upper-left pixels.
            lines.append(Line(box.origin.x * width, (1 - box.origin.y - box.size.height) * height,
                              (box.origin.x + box.size.width) * width, (1 - box.origin.y) * height,
                              str(candidates[0].string())))
        return sorted(lines, key=lambda line: (line.y0, line.x0))


async def recognize(data, scale, lang):
    from importers import ocr_amounts as shots
    objc, foundation, quartz, _ = _frameworks()
    with objc.autorelease_pool():
        source = quartz.CGImageSourceCreateWithData(
            foundation.NSData.dataWithBytes_length_(data, len(data)), None)
        if source is None:
            raise ValueError("screenshot image cannot be decoded")
        image = quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
        if image is None:
            raise ValueError("screenshot image cannot be decoded")
        width, height = quartz.CGImageGetWidth(image), quartz.CGImageGetHeight(image)
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("invalid image scale")
        cap = 10000.0
        factor = max(1.0, min(scale, cap / max(width, height)))
        lines = _lines(_resize(quartz, image, factor), lang, width=width, height=height)

        async def read_crop(box, factor):
            left, top, right, bottom = box
            crop = quartz.CGImageCreateWithImageInRect(
                image, ((left, top), (right - left, bottom - top)))
            if crop is None:
                raise ValueError("screenshot region cannot be decoded")
            scaled = _resize(quartz, crop, factor)
            return [line.text for line in _lines(scaled, lang, width=right - left, height=bottom - top)]

        scales = shots._crop_scales(width, height, cap)
        lines = await shots._verify_amount_lines(lines, width, height, read_crop, scales)
        lines = await shots._verify_refund_lines(lines, width, height, read_crop, scales)
        return width, height, lines
