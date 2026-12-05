import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
// tune-ground.swift <a.jpg> <b.jpg|-> <mix 0-1> <out.jpg> <saturation> <brightness> <rMul> <gMul> <bMul>
// Makes the in-between grounds: blends picture a with b (Soft = Firm + Heavy), then shifts its colour (Hard, Good, Sand, Wet dirt).
let a = CommandLine.arguments
func load(_ p: String) -> [UInt8] {
  let img = CGImageSourceCreateImageAtIndex(CGImageSourceCreateWithURL(URL(fileURLWithPath: p) as CFURL, nil)!, 0, nil)!
  var px = [UInt8](repeating: 0, count: 2518*358*4)
  let c = CGContext(data: &px, width: 2518, height: 358, bitsPerComponent: 8, bytesPerRow: 2518*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
  c.draw(img, in: CGRect(x: 0, y: 0, width: 2518, height: 358)); return px
}
var p = load(a[1]); let t = Double(a[3])!
if a[2] != "-" { let q = load(a[2]); for i in 0..<p.count { p[i] = UInt8(Double(p[i])*(1-t) + Double(q[i])*t) } }
let sat = Double(a[5])!, bri = Double(a[6])!, mul = [Double(a[7])!, Double(a[8])!, Double(a[9])!]
for i in stride(from: 0, to: p.count, by: 4) {
  let r = Double(p[i]), g = Double(p[i+1]), b = Double(p[i+2]), l = 0.299*r + 0.587*g + 0.114*b
  for (k, v) in [r, g, b].enumerated() { p[i+k] = UInt8(max(0, min(255, (l + (v - l)*sat)*bri*mul[k]))) }
}
let ctx = CGContext(data: &p, width: 2518, height: 358, bitsPerComponent: 8, bytesPerRow: 2518*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[4]) as CFURL, UTType.jpeg.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(dst, ctx.makeImage()!, [kCGImageDestinationLossyCompressionQuality: 0.86] as CFDictionary)
CGImageDestinationFinalize(dst); print("ok", a[4])
