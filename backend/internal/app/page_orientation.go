package app

import (
	"bytes"
	"encoding/binary"
	"errors"
	"hash/crc32"
	"image"
	"image/color"
	"io"
	"os"
)

// maxOrientationScanBytes bounds how much of a stored page the orientation
// readers read. The JPEG reader scans markers from SOI up to SOS (or the first
// Exif APP1) and the PNG reader scans chunks up to IDAT or IEND within this
// window; neither seeks or reads beyond it.
const maxOrientationScanBytes = 64 << 10

// maxPNGHeaderChunks bounds how many PNG chunks are scanned before IDAT.
const maxPNGHeaderChunks = 1024

var (
	errUnsupportedOrientation = errors.New("page image has an EXIF orientation other than 1")
	errUnsupportedColorModel  = errors.New("page image uses the CMYK color model")
	// errOrientationUnverifiable means the JPEG header could not be scanned
	// within bounds (malformed, truncated, or metadata larger than the scan
	// window). Callers fail closed and treat it like an unsupported orientation.
	errOrientationUnverifiable = errors.New("page image orientation could not be verified")
)

// jpegOrientation returns the EXIF orientation of a JPEG from its leading
// bytes. header must be the first bytes of the file (at most
// maxOrientationScanBytes). Only the first Exif APP1 segment counts, matching browser decoders. A
// JPEG without one has orientation 1. Only IFD0 is read and no IFD links are
// followed, so the parse is linear in len(header) and cannot loop.
func jpegOrientation(header []byte) (int, error) {
	if len(header) < 2 || header[0] != 0xFF || header[1] != 0xD8 {
		return 0, errOrientationUnverifiable
	}
	for i := 2; ; {
		// A marker is 0xFF, optional 0xFF fill bytes, then the marker code.
		if i >= len(header) || header[i] != 0xFF {
			return 0, errOrientationUnverifiable
		}
		for i < len(header) && header[i] == 0xFF {
			i++
		}
		if i >= len(header) {
			return 0, errOrientationUnverifiable
		}
		marker := header[i]
		i++
		switch {
		case marker == 0xDA: // SOS: no Exif APP1 before image data.
			return 1, nil
		case marker == 0x00 || marker == 0x01 || marker == 0xD8 || marker == 0xD9 || (marker >= 0xD0 && marker <= 0xD7):
			// Stuffed byte, TEM, SOI, EOI, or RSTn are invalid before SOS.
			return 0, errOrientationUnverifiable
		}
		if i+2 > len(header) {
			return 0, errOrientationUnverifiable
		}
		length := int(binary.BigEndian.Uint16(header[i : i+2]))
		if length < 2 || i+length > len(header) {
			// Truncated file, or a segment extending past the scan window.
			return 0, errOrientationUnverifiable
		}
		segment := header[i+2 : i+length]
		i += length
		if marker == 0xE1 && len(segment) >= 6 && bytes.Equal(segment[:5], []byte("Exif\x00")) {
			return exifOrientation(segment[6:])
		}
	}
}

// exifOrientation reads the Orientation tag (0x0112) from IFD0 of a TIFF
// structure. A missing tag means orientation 1. A malformed header, an IFD
// outside tiff, a wrongly typed or duplicated tag, or a value outside 1..8 is
// an error.
func exifOrientation(tiff []byte) (int, error) {
	if len(tiff) < 8 {
		return 0, errOrientationUnverifiable
	}
	var order binary.ByteOrder
	switch {
	case tiff[0] == 'I' && tiff[1] == 'I':
		order = binary.LittleEndian
	case tiff[0] == 'M' && tiff[1] == 'M':
		order = binary.BigEndian
	default:
		return 0, errOrientationUnverifiable
	}
	if order.Uint16(tiff[2:4]) != 42 {
		return 0, errOrientationUnverifiable
	}
	offset := uint64(order.Uint32(tiff[4:8]))
	if offset < 8 || offset+2 > uint64(len(tiff)) {
		return 0, errOrientationUnverifiable
	}
	count := uint64(order.Uint16(tiff[offset : offset+2]))
	entries := offset + 2
	if entries+count*12 > uint64(len(tiff)) {
		return 0, errOrientationUnverifiable
	}
	orientation := 0
	for n := uint64(0); n < count; n++ {
		entry := tiff[entries+n*12 : entries+n*12+12]
		if order.Uint16(entry[0:2]) != 0x0112 {
			continue
		}
		// SHORT (type 3), count 1, value left-justified in the 4-byte field.
		if orientation != 0 || order.Uint16(entry[2:4]) != 3 || order.Uint32(entry[4:8]) != 1 {
			return 0, errOrientationUnverifiable
		}
		orientation = int(order.Uint16(entry[8:10]))
		if orientation < 1 || orientation > 8 {
			return 0, errOrientationUnverifiable
		}
	}
	if orientation == 0 {
		return 1, nil
	}
	return orientation, nil
}

var pngSignature = []byte("\x89PNG\r\n\x1a\n")

// pngOrientation returns the EXIF orientation from a PNG eXIf chunk, read from
// the file's leading bytes (at most maxOrientationScanBytes). Browsers
// (Chromium measured) rotate PNGs by eXIf, so it matters as much as JPEG EXIF.
// Chunks are scanned from the signature up to IDAT or IEND; every scanned
// chunk must fit in header and pass its CRC. A PNG without eXIf before IDAT
// has orientation 1. More than one eXIf chunk is rejected: the PNG
// specification allows only one, and decoders differ on which one they use.
// The eXIf payload is a bare TIFF structure parsed by exifOrientation.
func pngOrientation(header []byte) (int, error) {
	if len(header) < len(pngSignature) || !bytes.Equal(header[:len(pngSignature)], pngSignature) {
		return 0, errOrientationUnverifiable
	}
	var exif []byte
	found := false
	i := len(pngSignature)
	for chunks := 0; chunks < maxPNGHeaderChunks; chunks++ {
		if i+8 > len(header) {
			return 0, errOrientationUnverifiable
		}
		length := uint64(binary.BigEndian.Uint32(header[i : i+4]))
		kind := string(header[i+4 : i+8])
		if length > 0x7FFFFFFF || (chunks == 0 && kind != "IHDR") {
			return 0, errOrientationUnverifiable
		}
		if kind == "IDAT" || kind == "IEND" {
			if !found {
				return 1, nil
			}
			return exifOrientation(exif)
		}
		end := uint64(i) + 8 + length + 4
		if end > uint64(len(header)) {
			// Truncated file, or chunks before IDAT larger than the scan window.
			return 0, errOrientationUnverifiable
		}
		data := header[i+8 : i+8+int(length)]
		if crc32.ChecksumIEEE(header[i+4:i+8+int(length)]) != binary.BigEndian.Uint32(header[i+8+int(length):end]) {
			return 0, errOrientationUnverifiable
		}
		if kind == "eXIf" {
			if found {
				return 0, errOrientationUnverifiable
			}
			exif, found = data, true
		}
		i = int(end)
	}
	return 0, errOrientationUnverifiable
}

// pageOrientationFromHeader returns the EXIF orientation (1..8) of a page from
// its leading bytes (at most maxOrientationScanBytes), sniffing the format
// from magic bytes: JPEG APP1 Exif, PNG eXIf, and GIF (always 1). It returns 0
// when the format is unknown or the orientation cannot be verified.
func pageOrientationFromHeader(header []byte) int {
	var orientation int
	var err error
	switch {
	case bytes.HasPrefix(header, []byte{0xFF, 0xD8}):
		orientation, err = jpegOrientation(header)
	case bytes.HasPrefix(header, pngSignature):
		orientation, err = pngOrientation(header)
	case bytes.HasPrefix(header, []byte("GIF87a")), bytes.HasPrefix(header, []byte("GIF89a")):
		orientation = 1
	}
	if err != nil {
		return 0
	}
	return orientation
}

// checkBrowserInferencePageFile enforces the browser-inference raster rules on
// a stored page file: EXIF orientation (JPEG APP1 or PNG eXIf; GIF has none)
// must be 1 and the color model must not be CMYK. It reads at
// most maxOrientationScanBytes for orientation plus what image.DecodeConfig
// needs. It returns errUnsupportedOrientation, errOrientationUnverifiable,
// errUnsupportedColorModel, or an I/O or decode error.
func checkBrowserInferencePageFile(path string) error {
	file, err := os.Open(path)
	if err != nil {
		return err
	}
	defer file.Close()
	header := make([]byte, maxOrientationScanBytes)
	n, err := io.ReadFull(file, header)
	if err != nil && !errors.Is(err, io.EOF) && !errors.Is(err, io.ErrUnexpectedEOF) {
		return err
	}
	header = header[:n]
	config, format, err := image.DecodeConfig(io.MultiReader(bytes.NewReader(header), file))
	if err != nil {
		return err
	}
	orientation := 1
	switch format {
	case "jpeg":
		orientation, err = jpegOrientation(header)
	case "png":
		orientation, err = pngOrientation(header)
	}
	if err != nil {
		return err
	}
	if orientation != 1 {
		return errUnsupportedOrientation
	}
	if config.ColorModel == color.CMYKModel {
		return errUnsupportedColorModel
	}
	return nil
}
