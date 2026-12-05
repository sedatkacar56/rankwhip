import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
// make-horse-sheet.swift <sheet.png> <frames> <out.png> [noseX=230] [helmetY=15]  (nose / helmet-top position inside a source frame)
// Cuts each frame of a white-background sprite sheet out of its background (flood fill from the frame edges,
// soft edge by lightness) and places it in a 400x250 cell where the old horses stand: nose at x 383, helmet at y 8.
let a = CommandLine.arguments, n = Int(a[2])!
let img = CGImageSourceCreateImageAtIndex(CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil)!, 0, nil)!
let W = img.width, H = img.height, fw = W / n
var px = [UInt8](repeating: 0, count: W*H*4)
let c = CGContext(data: &px, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
c.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H))
func mn(_ i: Int) -> Int { min(Int(px[i]), Int(px[i+1]), Int(px[i+2])) }
func spread(_ i: Int) -> Int { max(Int(px[i]), Int(px[i+1]), Int(px[i+2])) - mn(i) }
var bg = [Bool](repeating: false, count: W*H)
for f in 0..<n {
  let x0 = f*fw, x1 = x0 + fw
  var stack: [Int] = []
  for x in x0..<x1 { stack.append(x); stack.append((H-1)*W + x) }
  for y in 0..<H { stack.append(y*W + x0); stack.append(y*W + x1 - 1) }
  while let p = stack.popLast() {
    if bg[p] { continue }
    // below the belly only legs and the picture's faint ground shadow are there, so the shadow can go too
    let i = p*4; if mn(i) < ((p / W) > 104 ? 222 : 247) || spread(i) > 12 { continue }
    bg[p] = true; let x = p % W, y = p / W
    if x > x0 { stack.append(p-1) }; if x < x1-1 { stack.append(p+1) }
    if y > 0 { stack.append(p-W) }; if y < H-1 { stack.append(p+W) }
  }
}
// light gaps closed in by the legs (frames where the legs gather under the belly) are background too
do {
  var seen = [Bool](repeating: false, count: W*H)
  for start in (104*W)..<(W*H) where !bg[start] && !seen[start] && mn(start*4) >= 222 && spread(start*4) <= 12 {
    var comp: [Int] = [], stack = [start]; seen[start] = true
    while let p = stack.popLast() {
      comp.append(p); let x = p % W, y = p / W
      for q in [x > 0 ? p-1 : -1, x < W-1 ? p+1 : -1, y > 104 ? p-W : -1, y < H-1 ? p+W : -1] where q >= 0 && !seen[q] && !bg[q] && mn(q*4) >= 222 && spread(q*4) <= 12 { seen[q] = true; stack.append(q) }
    }
    if comp.count >= 60 { for p in comp { bg[p] = true } }
  }
}
// only pure white floods (so white silks and saddle cloth inside the outline stay solid); then a 2-pixel
// light fringe next to the background is added so the edge fades instead of leaving a white halo
var edge = bg
for _ in 0..<2 {
  var next = edge
  for p in 0..<(W*H) where !edge[p] && mn(p*4) >= 214 {
    let x = p % W, y = p / W
    if (x > 0 && edge[p-1]) || (x < W-1 && edge[p+1]) || (y > 0 && edge[p-W]) || (y < H-1 && edge[p+W]) { next[p] = true }
  }
  edge = next
}
bg = edge
// alpha: background pixels fade out by lightness so the fringe is soft instead of a white halo
var out = [UInt8](repeating: 0, count: W*H*4)
for p in 0..<(W*H) {
  let i = p*4
  var al = 255.0
  if bg[p] { al = max(0, min(255, Double(250 - mn(i)) * 255 / 24)) }
  // a background-coloured fringe: darken it to the horse's grey instead of white
  let k = al / 255
  for ch in 0..<3 { var v = Double(px[i+ch]); if bg[p] { v = min(v, 205) }; out[i+ch] = UInt8(v * k) }
  out[i+3] = UInt8(al)
}
let src = CGContext(data: &out, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!.makeImage()!
let noseX = a.count > 4 ? Double(a[4])! : 230, helmetY = a.count > 5 ? Double(a[5])! : 15
let CW = 400, CH = 250, s = 352.0 / 225.0, ox = 383.0 - noseX*s, oy = 8.0 - helmetY*s
let dst = CGContext(data: nil, width: CW*n, height: CH, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
dst.interpolationQuality = .high
for f in 0..<n {
  let cell = src.cropping(to: CGRect(x: f*fw, y: 0, width: fw, height: H))!
  // CoreGraphics y runs upward: place the cell so its top row lands at oy from the top
  let dw = Double(fw)*s, dh = Double(H)*s
  dst.draw(cell, in: CGRect(x: Double(f*CW) + ox, y: Double(CH) - oy - dh, width: dw, height: dh))
}
let d = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[3]) as CFURL, UTType.png.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(d, dst.makeImage()!, nil); CGImageDestinationFinalize(d); print("ok \(CW*n)x\(CH)")
