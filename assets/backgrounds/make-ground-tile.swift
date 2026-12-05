import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
// make-ground-tile.swift <in.png> <out.jpg> [saturation=1] [brightness=1]
// Builds the 2518x358 race ground from a painted picture that already repeats left to right: the last 120 columns
// are blended into the first ones so the join has no seam, then the picture is sized to the ground.
let a = CommandLine.arguments
let sat = a.count > 3 ? Double(a[3])! : 1, bri = a.count > 4 ? Double(a[4])! : 1
let img = CGImageSourceCreateImageAtIndex(CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil)!, 0, nil)!
let SW = img.width, SH = img.height, B = 120, TW = SW - B
var sp = [UInt8](repeating: 0, count: SW*SH*4)
CGContext(data: &sp, width: SW, height: SH, bitsPerComponent: 8, bytesPerRow: SW*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!.draw(img, in: CGRect(x: 0, y: 0, width: SW, height: SH))
var tp = [UInt8](repeating: 255, count: TW*SH*4)
for y in 0..<SH { for x in 0..<TW {
  let o = (y*TW + x)*4, i = (y*SW + x)*4
  if x < B { let t = Double(x)/Double(B), j = (y*SW + x + TW)*4
    for k in 0..<3 { tp[o+k] = UInt8(Double(sp[j+k])*(1-t) + Double(sp[i+k])*t) } }
  else { for k in 0..<3 { tp[o+k] = sp[i+k] } }
  let r = Double(tp[o]), g = Double(tp[o+1]), b = Double(tp[o+2]), l = 0.299*r + 0.587*g + 0.114*b
  for (k, v) in [r, g, b].enumerated() { tp[o+k] = UInt8(max(0, min(255, (l + (v - l)*sat)*bri))) }
} }
let tile = CGContext(data: &tp, width: TW, height: SH, bitsPerComponent: 8, bytesPerRow: TW*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!.makeImage()!
let W = 2518, H = 358
let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.interpolationQuality = .high; ctx.draw(tile, in: CGRect(x: 0, y: 0, width: W, height: H))
let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[2]) as CFURL, UTType.jpeg.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(dst, ctx.makeImage()!, [kCGImageDestinationLossyCompressionQuality: 0.86] as CFDictionary)
CGImageDestinationFinalize(dst); print("ok \(W)x\(H)", a[2])
