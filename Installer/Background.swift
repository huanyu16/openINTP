import AppKit

// Finder lays out the canvas in points. Supply both standard and Retina TIFF pages.
func render(scale: Int) throws -> NSBitmapImageRep {
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 680 * scale,
        pixelsHigh: 396 * scale, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
        isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0),
        let context = NSGraphicsContext(bitmapImageRep: rep) else { throw CocoaError(.fileWriteUnknown) }
    NSGraphicsContext.saveGraphicsState()
    defer { NSGraphicsContext.restoreGraphicsState() }
    NSGraphicsContext.current = context
    context.cgContext.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
    let canvas = CGRect(x: 0, y: 0, width: 680, height: 396)
    let sky = NSColor(srgbRed: 0.91, green: 0.947, blue: 0.99, alpha: 1)
    let ink = NSColor(srgbRed: 0.09, green: 0.17, blue: 0.29, alpha: 1)
    let blue = NSColor(srgbRed: 0.14, green: 0.38, blue: 0.73, alpha: 1)
    NSGradient(starting: .white, ending: sky)!.draw(in: canvas, angle: 90)
    func center(_ text: String, y: CGFloat, size: CGFloat, weight: NSFont.Weight, color: NSColor) {
        let style: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: size, weight: weight), .foregroundColor: color
        ]
        let metrics = (text as NSString).size(withAttributes: style)
        (text as NSString).draw(at: CGPoint(x: round((680 - metrics.width) / 2),
                                            y: round(396 - y - metrics.height / 2)), withAttributes: style)
    }
    center("将 openINTP 拖到右侧文件夹", y: 56, size: 25, weight: .semibold, color: ink)
    for x in [160,520] {
        let ring = NSBezierPath(ovalIn: CGRect(x: x - 76, y: 396 - 184 - 76, width: 152, height: 152))
        NSColor.white.withAlphaComponent(0.68).setFill()
        ring.fill()
        blue.withAlphaComponent(0.10).setStroke()
        ring.lineWidth = 1
        ring.stroke()
    }
    let arrow = NSBezierPath()
    arrow.lineWidth = 5
    arrow.lineCapStyle = .round
    arrow.lineJoinStyle = .round
    arrow.move(to: CGPoint(x: 285, y: 212))
    arrow.line(to: CGPoint(x: 394, y: 212))
    arrow.move(to: CGPoint(x: 377, y: 229))
    arrow.line(to: CGPoint(x: 394, y: 212))
    arrow.line(to: CGPoint(x: 377, y: 195))
    blue.setStroke()
    arrow.stroke()
    center("复制完成后，从「应用程序」打开 openINTP。", y: 343, size: 15,
           weight: .regular, color: ink.withAlphaComponent(0.76))
    context.flushGraphics()
    rep.size = NSSize(width: 680, height: 396)
    return rep
}

let pages = try [1, 2].map { try render(scale: $0) }
guard CommandLine.arguments.count == 2,
      let tiff = NSBitmapImageRep.representationOfImageReps(in: pages, using: .tiff,
        properties: [.compressionMethod: NSBitmapImageRep.TIFFCompression.lzw.rawValue]) else {
    throw CocoaError(.fileWriteUnknown)
}
try tiff.write(to: URL(fileURLWithPath: CommandLine.arguments[1]), options: .atomic)
