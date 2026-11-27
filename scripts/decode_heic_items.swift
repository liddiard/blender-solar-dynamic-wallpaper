// Decode every image item of a HEIC into a PNG using macOS ImageIO.
//
// Verification helper for build_wallpaper.py. heif-convert (libheif) does not
// honour the embedded ICC profile, so its decoded values cannot be compared
// against the graded PNGs. ImageIO is the decoder macOS itself will use when it
// renders the wallpaper, which makes it the right reference.
//
//     swift scripts/decode_heic_items.swift wallpaper.heic output-dir
//
// Writes item-1.png, item-2.png, ... and prints the item count.

import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

let arguments = CommandLine.arguments
guard arguments.count == 3 else {
    FileHandle.standardError.write("usage: decode_heic_items.swift <heic> <outdir>\n".data(using: .utf8)!)
    exit(2)
}

let sourceURL = URL(fileURLWithPath: arguments[1])
let outputDirectory = URL(fileURLWithPath: arguments[2])

guard let source = CGImageSourceCreateWithURL(sourceURL as CFURL, nil) else {
    FileHandle.standardError.write("cannot open \(sourceURL.path)\n".data(using: .utf8)!)
    exit(1)
}

let count = CGImageSourceGetCount(source)
for index in 0..<count {
    guard let image = CGImageSourceCreateImageAtIndex(source, index, nil) else {
        FileHandle.standardError.write("cannot decode item \(index + 1)\n".data(using: .utf8)!)
        exit(1)
    }
    let destination = outputDirectory.appendingPathComponent("item-\(index + 1).png")
    guard let handle = CGImageDestinationCreateWithURL(
        destination as CFURL,
        UTType.png.identifier as CFString,
        1,
        nil
    ) else {
        FileHandle.standardError.write("cannot create \(destination.path)\n".data(using: .utf8)!)
        exit(1)
    }
    CGImageDestinationAddImage(handle, image, nil)
    guard CGImageDestinationFinalize(handle) else {
        FileHandle.standardError.write("cannot write \(destination.path)\n".data(using: .utf8)!)
        exit(1)
    }
}

print(count)
