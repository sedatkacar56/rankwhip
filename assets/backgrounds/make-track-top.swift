import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

let args = CommandLine.arguments
let scenePath = args[1], fencePath = args[2], outPath = args[3]
let srcTop = Double(args[4])!, srcBottom = Double(args[5])!   // rows of the scene to use
let sceneH = Double(args[6])!                                 // height of scenery in the band
let fenceFrom = Int(args[7])!, fenceTo = Int(args[8])!        // rows of 7.jpg holding the fence

func load(_ p: String) -> CGImage {
  let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: p) as CFURL, nil)!
  return CGImageSourceCreateImageAtIndex(src, 0, nil)!
}
let scene = load(scenePath), fence = load(fencePath)
let W = 2518, H = 250, half = Double(W) / 2
let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0,
                    space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.interpolationQuality = .high
// scene crop (CG y-axis is bottom-up)
let crop = scene.cropping(to: CGRect(x: 0, y: srcTop, width: Double(scene.width), height: srcBottom - srcTop))!
let sceneRect = CGRect(x: 0, y: Double(H) - sceneH, width: half, height: sceneH)
ctx.draw(crop, in: sceneRect)
// mirrored copy on the right half -> seamless repeat
ctx.saveGState(); ctx.translateBy(x: Double(W), y: 0); ctx.scaleBy(x: -1, y: 1); ctx.draw(crop, in: sceneRect); ctx.restoreGState()
// fence band from the game's own lower fence strip, at the bottom
let fh = fenceTo - fenceFrom
let fcrop = fence.cropping(to: CGRect(x: 0, y: fenceFrom, width: fence.width, height: fh))!
let fenceRect = CGRect(x: 0, y: 0, width: Double(W), height: Double(fh))
// soft fade: draw fence band with a gradient mask on its top 14px
ctx.saveGState()
let mask = CGContext(data: nil, width: W, height: fh, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)!
for y in 0..<fh { let fromTop = fh - 1 - y; let a = min(1.0, Double(fromTop) / 14.0); mask.setFillColor(gray: a, alpha: 1); mask.fill(CGRect(x: 0, y: y, width: W, height: 1)) }
ctx.clip(to: fenceRect, mask: mask.makeImage()!)
ctx.draw(fcrop, in: fenceRect)
ctx.restoreGState()
let img = ctx.makeImage()!
let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: outPath) as CFURL, UTType.jpeg.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(dest, img, [kCGImageDestinationLossyCompressionQuality: 0.88] as CFDictionary)
CGImageDestinationFinalize(dest)
print("ok \(W)x\(H)")
