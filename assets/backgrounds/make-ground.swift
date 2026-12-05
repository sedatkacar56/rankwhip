import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
// make-ground.swift <in.png> <out.jpg> [saturation=1] [brightness=1] [srcTop=0]  (srcTop: skip this many picture rows so the worn lane sits under the hooves)
// Builds the 2518x358 race ground (stage rows 250-608): the picture plus a mirrored copy so the repeat has no seam.
let a = CommandLine.arguments
let sat = a.count > 3 ? Double(a[3])! : 1, bri = a.count > 4 ? Double(a[4])! : 1
let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil)!
let full = CGImageSourceCreateImageAtIndex(src, 0, nil)!
let top = a.count > 5 ? Int(a[5])! : 0
let img = full.cropping(to: CGRect(x: 0, y: top, width: full.width, height: full.height - top))!
let W = 2518, H = 358, half = W/2
var px = [UInt8](repeating: 0, count: W*H*4)
let ctx = CGContext(data: &px, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.interpolationQuality = .high
ctx.draw(img, in: CGRect(x: 0, y: 0, width: half, height: H))
ctx.saveGState(); ctx.translateBy(x: CGFloat(W), y: 0); ctx.scaleBy(x: -1, y: 1)
ctx.draw(img, in: CGRect(x: 0, y: 0, width: half, height: H)); ctx.restoreGState()
for i in stride(from: 0, to: px.count, by: 4) {
  let r = Double(px[i]), g = Double(px[i+1]), b = Double(px[i+2]), l = 0.299*r + 0.587*g + 0.114*b
  for (k, v) in [r, g, b].enumerated() { px[i+k] = UInt8(max(0, min(255, (l + (v - l)*sat)*bri))) }
}
let out = ctx.makeImage()!
let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[2]) as CFURL, UTType.jpeg.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(dst, out, [kCGImageDestinationLossyCompressionQuality: 0.86] as CFDictionary)
CGImageDestinationFinalize(dst); print("ok \(W)x\(H)")
