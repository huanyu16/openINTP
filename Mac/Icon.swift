// Generate the macOS icon family from a single scalable drawing.
// swiftc Icon.swift -o draw-icon && ./draw-icon AppIcon.iconset
import AppKit

private typealias Point = NSPoint

private func color(_ rgb: Int, _ alpha: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat(rgb >> 16 & 255) / 255,
            green: CGFloat(rgb >> 8 & 255) / 255,
            blue: CGFloat(rgb & 255) / 255, alpha: alpha)
}

private func isolate(_ draw: () -> Void) {
    NSGraphicsContext.saveGraphicsState()
    draw()
    NSGraphicsContext.restoreGraphicsState()
}

private func light(_ center: Point, _ radius: CGFloat, _ tint: Int, _ opacity: CGFloat) {
    let wash = NSGradient(colors: [color(tint, opacity), color(tint, opacity * 0.4), color(tint, 0)])!
    wash.draw(fromCenter: center, radius: 0, toCenter: center, radius: radius, options: [])
}

private func shadow(_ tint: Int, _ opacity: CGFloat, _ blur: CGFloat, _ offset: CGFloat) {
    let shadow = NSShadow()
    shadow.shadowColor = color(tint, opacity)
    shadow.shadowBlurRadius = blur
    shadow.shadowOffset = NSSize(width: 0, height: offset)
    shadow.set()
}

// Tangent-continuous corners, with the standard 100-unit clear margin at 1024 px.
private func tile(_ margin: CGFloat) -> NSBezierPath {
    let path = NSBezierPath()
    let half = 512 - margin
    let r = half * 0.625
    func p(_ a: CGFloat, _ b: CGFloat, _ quadrant: Int) -> Point {
        let u = half - a * r, v = half - b * r
        switch quadrant {
        case 0: return Point(x: 512 + u, y: 512 + v)
        case 1: return Point(x: 512 - v, y: 512 + u)
        case 2: return Point(x: 512 - u, y: 512 - v)
        default: return Point(x: 512 + v, y: 512 - u)
        }
    }
    for i in 0..<4 {
        let start = p(0, 1, i)
        if i == 0 { path.move(to: start) } else { path.line(to: start) }
        path.curve(to: p(0.18, 0.18, i), controlPoint1: p(0, 0.53, i), controlPoint2: p(0.006, 0.354, i))
        path.curve(to: p(1, 0, i), controlPoint1: p(0.354, 0.006, i), controlPoint2: p(0.53, 0, i))
    }
    path.close()
    return path
}

private func spark(_ center: Point, _ w: CGFloat, _ h: CGFloat) -> NSBezierPath {
    let path = NSBezierPath()
    func p(_ x: CGFloat, _ y: CGFloat) -> Point {
        Point(x: center.x + x * w, y: center.y + y * h)
    }
    path.move(to: p(0, 1))
    path.curve(to: p(1, 0), controlPoint1: p(0.15, 0.27), controlPoint2: p(0.24, 0.15))
    path.curve(to: p(0, -1), controlPoint1: p(0.24, -0.15), controlPoint2: p(0.15, -0.27))
    path.curve(to: p(-1, 0), controlPoint1: p(-0.15, -0.27), controlPoint2: p(-0.24, -0.15))
    path.curve(to: p(0, 1), controlPoint1: p(-0.24, 0.15), controlPoint2: p(-0.15, 0.27))
    path.close()
    return path
}

private func drawIcon(_ pixels: Int, in cg: CGContext) {
    let scale = CGFloat(pixels) / 1024
    cg.scaleBy(x: scale, y: scale)
    cg.setAllowsAntialiasing(true)
    cg.setShouldAntialias(true)
    let tiny = pixels <= 32
    let tilePath = tile(pixels == 16 ? 96 : 100)
    isolate {
        shadow(0x100A31, 0.29, scale * 19, scale * -12)
        color(0x191535).setFill()
        tilePath.fill()
    }
    tilePath.addClip()
    NSGradient(colors: [color(0x524592), color(0x262057), color(0x141535)])!
        .draw(in: tilePath, angle: -67)
    light(Point(x: 210, y: 858), 700, 0x8872FC, 0.43)
    light(Point(x: 180, y: 152), 490, 0x4032D3, 0.46)
    light(Point(x: 927, y: 420), 395, 0x6148B0, 0.31)
    if !tiny {
        isolate {
            let rim = tile(102)
            rim.lineWidth = 5
            color(0xEBE6FF, 0.16).setStroke()
            rim.stroke()
        }
    }

    // Compute the orbit intersection in local coordinates to keep the star anchored.
    let a: CGFloat = 348, b: CGFloat = 120, r: CGFloat = 228
    var axis = CGAffineTransform(translationX: 504, y: 488).rotated(by: 29 * .pi / 180)
    let x = a * sqrt((r*r - b*b) / (a*a - b*b))
    let y = sqrt(r*r - x*x)
    let star = Point(x: x, y: y).applying(axis)
    let circle = CGPath(ellipseIn: CGRect(x: -r, y: -r, width: 2*r, height: 2*r), transform: &axis)
    let orbit = CGPath(ellipseIn: CGRect(x: -a, y: -b, width: 2*a, height: 2*b), transform: &axis)
    let weight: CGFloat = pixels == 16 ? 61 : pixels == 32 ? 43 : pixels <= 64 ? 33 : 26
    func stroke(_ curve: CGPath, width: CGFloat, from: Int, to: Int,
                start: Point = Point(x: 262, y: 260), end: Point = Point(x: 778, y: 740)) {
        isolate {
            if !tiny {
                isolate {
                    shadow(0x08052C, 0.68, 12 * scale, -6 * scale)
                    cg.addPath(curve)
                    cg.setStrokeColor(color(0x393266).cgColor)
                    cg.setLineWidth(width - 2)
                    cg.strokePath()
                }
            }
            cg.addPath(curve)
            cg.setLineWidth(width)
            cg.replacePathWithStrokedPath()
            cg.clip()
            NSGradient(starting: color(from), ending: color(to))!
                .draw(from: start, to: end, options: [.drawsBeforeStartingLocation, .drawsAfterEndingLocation])
        }
    }
    // Shade both passes of the tilted ring along the same axis, so its tips stay seamless.
    func drawOrbit() {
        stroke(orbit, width: weight, from: 0xA794F8, to: 0xFAF8FF,
               start: Point(x: 0, y: b).applying(axis), end: Point(x: 0, y: -b).applying(axis))
    }
    drawOrbit()
    stroke(circle, width: weight, from: 0xB3ABFF, to: 0xF8F6FF)
    isolate {
        let front = CGPath(rect: CGRect(x: -r-65, y: -b-100, width: 2*r+130, height: b+100), transform: &axis)
        cg.setShouldAntialias(false)
        cg.addPath(front)
        cg.clip()
        cg.setShouldAntialias(true)
        drawOrbit()
    }

    light(star, 210, 0xFF9C37, 0.27)
    light(star, 108, 0xFFDA64, 0.54)
    let gem = spark(star, pixels == 16 ? 160 : tiny ? 136 : 110,
                    pixels == 16 ? 182 : tiny ? 158 : 130)
    isolate {
        shadow(0x351453, 0.65, 11 * scale, -4 * scale)
        color(0xFFBB4B).setFill()
        gem.fill()
    }
    NSGradient(colors: [color(0xFF982B), color(0xFFD353), color(0xFFF7B9)])!
        .draw(in: gem, angle: 64)
    if !tiny {
        color(0xFFF8D3, 0.8).setStroke()
        gem.lineWidth = 2.5
        gem.lineJoinStyle = .round
        gem.stroke()
    }
}

private func png(_ pixels: Int) throws -> Data {
    let cg = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                       bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                       bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let previous = NSGraphicsContext.current
    NSGraphicsContext.current = NSGraphicsContext(cgContext: cg, flipped: false)
    defer { NSGraphicsContext.current = previous }
    drawIcon(pixels, in: cg)
    guard let image = cg.makeImage(),
          let data = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
    else { throw CocoaError(.fileWriteUnknown) }
    return data
}

guard CommandLine.arguments.count == 2, CommandLine.arguments[1].hasSuffix(".iconset") else {
    FileHandle.standardError.write(Data("Usage: draw-icon <path.iconset>\n".utf8))
    exit(2)
}
let destination = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
try FileManager.default.createDirectory(at: destination, withIntermediateDirectories: true)
for points in [16, 32, 128, 256, 512] {
    for factor in [1, 2] {
        let suffix = factor == 2 ? "@2x" : ""
        let name = "icon_\(points)x\(points)\(suffix).png"
        try png(points * factor).write(to: destination.appendingPathComponent(name), options: .atomic)
    }
}
