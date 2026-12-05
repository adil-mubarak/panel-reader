package app

import (
	"bytes"
	"encoding/binary"
	"hash/crc32"
	"image"
	"image/color"
	"image/png"
	"math/rand"
	"net/http"
	"testing"
)

// pngChunk returns a PNG chunk with a correct length and CRC.
func pngChunk(kind string, data []byte) []byte {
	var out bytes.Buffer
	_ = binary.Write(&out, binary.BigEndian, uint32(len(data)))
	out.WriteString(kind)
	out.Write(data)
	_ = binary.Write(&out, binary.BigEndian, crc32.ChecksumIEEE(append([]byte(kind), data...)))
	return out.Bytes()
}

// pngWithChunks returns signature, IHDR, chunks, an empty IDAT, and IEND: a
// header the orientation reader can scan (not a decodable image).
func pngWithChunks(width, height uint32, chunks ...[]byte) []byte {
	ihdr := make([]byte, 13)
	binary.BigEndian.PutUint32(ihdr[0:], width)
	binary.BigEndian.PutUint32(ihdr[4:], height)
	ihdr[8], ihdr[9] = 8, 2
	out := append(append([]byte{}, pngSignature...), pngChunk("IHDR", ihdr)...)
	for _, chunk := range chunks {
		out = append(out, chunk...)
	}
	out = append(out, pngChunk("IDAT", nil)...)
	return append(out, pngChunk("IEND", nil)...)
}

// encodedPNG returns a real, decodable 40x60 RGB PNG generated in memory.
func encodedPNG(t *testing.T) []byte {
	t.Helper()
	img := image.NewRGBA(image.Rect(0, 0, 40, 60))
	for y := 0; y < 60; y++ {
		for x := 0; x < 40; x++ {
			img.Set(x, y, color.RGBA{R: uint8(x * 6), G: uint8(y * 4), B: 128, A: 255})
		}
	}
	var out bytes.Buffer
	if err := png.Encode(&out, img); err != nil {
		t.Fatal(err)
	}
	return out.Bytes()
}

// spliceAfterIHDR inserts chunks after the IHDR chunk of a PNG.
func spliceAfterIHDR(t *testing.T, contents []byte, chunks ...[]byte) []byte {
	t.Helper()
	at := len(pngSignature) + 8 + 13 + 4
	if len(contents) < at || string(contents[len(pngSignature)+4:len(pngSignature)+8]) != "IHDR" {
		t.Fatal("not a PNG with a leading IHDR")
	}
	out := append([]byte{}, contents[:at]...)
	for _, chunk := range chunks {
		out = append(out, chunk...)
	}
	return append(out, contents[at:]...)
}

// orientedPNG is a decodable 40x60 PNG with an eXIf orientation chunk.
func orientedPNG(t *testing.T, order binary.ByteOrder, value uint16) []byte {
	t.Helper()
	return spliceAfterIHDR(t, encodedPNG(t), pngChunk("eXIf", exifTIFF(order, orientationEntry(value))))
}

func TestPNGOrientationParsesEXIf(t *testing.T) {
	for _, order := range []binary.ByteOrder{binary.LittleEndian, binary.BigEndian} {
		for value := uint16(1); value <= 8; value++ {
			header := pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(order, orientationEntry(value))))
			if got, err := pngOrientation(header); err != nil || got != int(value) {
				t.Errorf("%v orientation %d: got %d, %v", order, value, got, err)
			}
		}
	}
	exif6 := pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(6)))
	cases := map[string]struct {
		header []byte
		want   int
	}{
		"no eXIf":                          {pngWithChunks(4, 6), 1},
		"IHDR then IEND only":              {headerOnlyPNG(4, 6), 1},
		"real encoded PNG":                 {encodedPNG(t), 1},
		"real encoded PNG with eXIf 3":     {orientedPNG(t, binary.LittleEndian, 3), 3},
		"eXIf without orientation tag":     {pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.LittleEndian, exifEntry{tag: 0x010F, kind: 2, count: 4}))), 1},
		"ancillary chunks before eXIf":     {pngWithChunks(4, 6, pngChunk("tEXt", []byte("Title\x00x")), pngChunk("gAMA", []byte{0, 0, 0xB1, 0x8F}), exif6), 6},
		"eXIf after IDAT is not scanned":   {append(pngWithChunks(4, 6)[:len(pngWithChunks(4, 6))-12], append(exif6, pngChunk("IEND", nil)...)...), 1},
		"large but in-window chunk before": {pngWithChunks(4, 6, pngChunk("iCCP", make([]byte, 60000)), exif6), 6},
	}
	for name, test := range cases {
		if got, err := pngOrientation(test.header); err != nil || got != test.want {
			t.Errorf("%s: got %d, %v; want %d", name, got, err, test.want)
		}
	}
}

func TestPNGOrientationFailsClosedOnMalformedHeaders(t *testing.T) {
	valid := pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.LittleEndian, orientationEntry(1))))
	eXIfAt := len(pngSignature) + 25
	corrupt := func(offset int) []byte {
		out := append([]byte{}, valid...)
		out[offset] ^= 0x01
		return out
	}
	hugeLength := append([]byte{}, valid...)
	binary.BigEndian.PutUint32(hugeLength[eXIfAt:], 0x80000000)
	pastWindow := append([]byte{}, valid...)
	binary.BigEndian.PutUint32(pastWindow[eXIfAt:], 0x7FFFFFFF)
	manyChunks := make([][]byte, maxPNGHeaderChunks)
	for i := range manyChunks {
		manyChunks[i] = pngChunk("tEXt", nil)
	}
	// Otherwise well-formed (eXIf 1, IDAT, IEND) but with no leading IHDR.
	noIHDR := append(append([]byte{}, pngSignature...), pngChunk("eXIf", exifTIFF(binary.LittleEndian, orientationEntry(1)))...)
	noIHDR = append(append(noIHDR, pngChunk("IDAT", nil)...), pngChunk("IEND", nil)...)
	// IDAT ends the scan, but its length must still be a valid PNG length.
	hugeIDAT := pngWithChunks(4, 6)
	binary.BigEndian.PutUint32(hugeIDAT[len(hugeIDAT)-24:], 0x80000000)
	cases := map[string][]byte{
		"empty":                         nil,
		"short signature":               pngSignature[:7],
		"bad signature":                 append([]byte("\x89PNG\r\n\x1a\x0b"), valid[8:]...),
		"JPEG bytes":                    minimalJPEGHeader(),
		"signature only":                pngSignature,
		"first chunk is not IHDR":       noIHDR,
		"IHDR CRC mismatch":             corrupt(len(pngSignature) + 8),
		"eXIf data CRC mismatch":        corrupt(eXIfAt + 8 + 9),
		"eXIf type CRC mismatch":        corrupt(eXIfAt + 7), // eXIf -> eXIg with the old CRC
		"eXIf stored CRC wrong":         corrupt(eXIfAt + 8 + len(exifTIFF(binary.LittleEndian, orientationEntry(1)))),
		"chunk length over 2^31-1":      hugeLength,
		"chunk length past window":      pastWindow,
		"IDAT length over 2^31-1":       hugeIDAT,
		"chunk before IDAT over window": pngWithChunks(4, 6, pngChunk("iCCP", make([]byte, maxOrientationScanBytes)))[:maxOrientationScanBytes],
		"too many chunks":               pngWithChunks(4, 6, manyChunks...),
		"no IDAT or IEND before end":    valid[:eXIfAt+12+len(exifTIFF(binary.LittleEndian, orientationEntry(1)))],
		"empty eXIf":                    pngWithChunks(4, 6, pngChunk("eXIf", nil)),
		"eXIf with JPEG Exif prefix":    pngWithChunks(4, 6, pngChunk("eXIf", append([]byte("Exif\x00\x00"), exifTIFF(binary.LittleEndian, orientationEntry(1))...))),
		"eXIf bad TIFF magic":           pngWithChunks(4, 6, pngChunk("eXIf", []byte("II\x2B\x00\x08\x00\x00\x00\x00\x00"))),
		"eXIf IFD offset past end":      pngWithChunks(4, 6, pngChunk("eXIf", []byte("MM\x00\x2A\xFF\xFF\xFF\xFF"))),
		"eXIf orientation 0":            pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(0)))),
		"eXIf orientation 9":            pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(9)))),
		"eXIf duplicate orientation":    pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(1), orientationEntry(6)))),
		"two eXIf chunks, 1 then 6":     pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(1))), pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(6)))),
		"two eXIf chunks, 6 then 1":     pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(6))), pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(1)))),
		"two identical eXIf chunks":     pngWithChunks(4, 6, pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(1))), pngChunk("eXIf", exifTIFF(binary.BigEndian, orientationEntry(1)))),
	}
	for name, header := range cases {
		if got, err := pngOrientation(header); err != errOrientationUnverifiable {
			t.Errorf("%s: got %d, %v; want errOrientationUnverifiable", name, got, err)
		}
	}
}

// Every prefix of an oriented PNG header is rejected or yields the full
// result, and none panics.
func TestPNGOrientationTruncatedPrefixes(t *testing.T) {
	full := pngWithChunks(4, 6, pngChunk("tEXt", []byte("k\x00v")), pngChunk("eXIf", exifTIFF(binary.LittleEndian, exifEntry{tag: 0x010F, kind: 2, count: 4}, orientationEntry(6))))
	for n := 0; n <= len(full); n++ {
		got, err := pngOrientation(full[:n])
		if err == nil && got != 6 {
			t.Fatalf("prefix %d: orientation %d, want 6 or an error", n, got)
		}
	}
}

// Random mutations of the eXIf payload are wrapped with a correct CRC, so they
// reach the TIFF parser instead of stopping at the CRC check; raw mutations of
// the whole header exercise the chunk scanner. Neither may panic or return an
// out-of-range orientation.
func TestPNGOrientationRandomMutationsNeverPanic(t *testing.T) {
	tiffs := [][]byte{
		exifTIFF(binary.LittleEndian, exifEntry{tag: 0x010F, kind: 2, count: 4}, orientationEntry(6)),
		exifTIFF(binary.BigEndian, orientationEntry(1)),
	}
	random := rand.New(rand.NewSource(2))
	mutate := func(data []byte) []byte {
		for edits := 1 + random.Intn(4); edits > 0 && len(data) > 0; edits-- {
			switch random.Intn(3) {
			case 0:
				data[random.Intn(len(data))] = byte(random.Intn(256))
			case 1:
				data = data[:random.Intn(len(data)+1)]
			case 2:
				at := random.Intn(len(data) + 1)
				data = append(data[:at], append([]byte{byte(random.Intn(256))}, data[at:]...)...)
			}
		}
		return data
	}
	check := func(i int, header []byte) {
		got, err := pngOrientation(header)
		if err != nil && err != errOrientationUnverifiable || err == nil && (got < 1 || got > 8) {
			t.Fatalf("mutation %d (%x): got %d, %v", i, header, got, err)
		}
	}
	for i := 0; i < 20000; i++ {
		tiff := mutate(append([]byte{}, tiffs[i%len(tiffs)]...))
		check(i, pngWithChunks(4, 6, pngChunk("eXIf", tiff)))
		check(i, mutate(pngWithChunks(4, 6, pngChunk("eXIf", tiffs[i%len(tiffs)]))))
	}
}

func TestSubmitBrowserDetectionPNGOrientation(t *testing.T) {
	base := encodedPNG(t)
	exif := func(value uint16) []byte {
		return pngChunk("eXIf", exifTIFF(binary.LittleEndian, orientationEntry(value)))
	}
	badCRC := exif(1)
	badCRC[len(badCRC)-1] ^= 0xFF
	for _, test := range []struct {
		name     string
		contents []byte
		wantCode string // empty means accepted
	}{
		{"no eXIf", base, ""},
		{"eXIf orientation 1", spliceAfterIHDR(t, base, exif(1)), ""},
		{"eXIf orientation 3", spliceAfterIHDR(t, base, exif(3)), "unsupported_orientation"},
		{"eXIf orientation 6 big-endian", orientedPNG(t, binary.BigEndian, 6), "unsupported_orientation"},
		{"eXIf orientation 8", spliceAfterIHDR(t, base, exif(8)), "unsupported_orientation"},
		{"malformed eXIf", spliceAfterIHDR(t, base, pngChunk("eXIf", []byte("XX*\x00"))), "unsupported_orientation"},
		{"eXIf CRC mismatch", spliceAfterIHDR(t, base, badCRC), "unsupported_orientation"},
		{"duplicate eXIf", spliceAfterIHDR(t, base, exif(1), exif(1)), "unsupported_orientation"},
	} {
		t.Run(test.name, func(t *testing.T) {
			a := newEdgeRuleApp(t, test.contents, 40, 60)
			before := loadBrowserPageState(t, a)
			response := submitEdgeRuleDetection(t, a, 40, 60)
			if test.wantCode == "" {
				if response.Code != http.StatusOK {
					t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
				}
				return
			}
			if response.Code != http.StatusUnprocessableEntity || browserErrorCode(t, response) != test.wantCode {
				t.Fatalf("status = %d, body = %s; want 422 %s", response.Code, response.Body.String(), test.wantCode)
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected detection changed state: before %#v after %#v", before, after)
			}
		})
	}
}
