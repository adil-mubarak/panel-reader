package app

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"image"
	"io"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/nwaples/rardecode/v2"
)

// errPDFRendererUnavailable is reported when pdftocairo or pdfinfo is missing;
// both are required so page sizes can be checked before rendering.
var errPDFRendererUnavailable = errors.New("PDF renderer unavailable")

const (
	// maxPagePixels and maxPageSide bound decoded page size so a small, highly
	// compressible image cannot exhaust memory in the reader or server detection.
	// 60 MP matches the browser inference limit; 65,535 is the JPEG side limit.
	maxPagePixels = 60_000_000
	maxPageSide   = 65_535
	pdfRenderDPI  = 160
)

// errPageTooLarge matches (errors.Is) every page-dimension rejection so callers
// can report it as a client error rather than an internal failure.
var errPageTooLarge = errors.New("page image exceeds the size limits")

type pageDimensionsError struct{ message string }

func (e pageDimensionsError) Error() string        { return e.message }
func (e pageDimensionsError) Is(target error) bool { return target == errPageTooLarge }

// checkPageDimensions rejects page images that are empty or exceed the page limits.
func checkPageDimensions(original string, width, height int) error {
	if width <= 0 || height <= 0 {
		return pageDimensionsError{fmt.Sprintf("%s has invalid image dimensions", original)}
	}
	if width > maxPageSide || height > maxPageSide || int64(width)*int64(height) > maxPagePixels {
		return pageDimensionsError{fmt.Sprintf("%s is too large (%d x %d pixels); pages are limited to %d megapixels and %d pixels per side", original, width, height, maxPagePixels/1_000_000, maxPageSide)}
	}
	return nil
}

// checkPageFileDimensions reads only the image header of a stored page and
// applies the page limits before any decoder or external detector sees it.
func checkPageFileDimensions(path, original string) error {
	file, err := os.Open(path)
	if err != nil {
		return err
	}
	defer file.Close()
	config, _, err := image.DecodeConfig(file)
	if err != nil {
		return err
	}
	return checkPageDimensions(original, config.Width, config.Height)
}

type progressFunc func(int, string)

func (a *App) importPages(ctx context.Context, extension, source, destination, comicID string, progress progressFunc) ([]extractedPage, error) {
	switch extension {
	case ".cbz":
		return a.extractCBZProgress(source, destination, comicID, progress)
	case ".cbr":
		return a.extractCBRProgress(source, destination, comicID, progress)
	case ".pdf":
		return a.renderPDF(ctx, source, destination, comicID, progress)
	default:
		return nil, errors.New("Unsupported comic format.")
	}
}

type stagedPage struct {
	original string
	path     string
}

func (a *App) extractCBR(archivePath, destination, comicID string) ([]extractedPage, error) {
	return a.extractCBRProgress(archivePath, destination, comicID, func(int, string) {})
}

func (a *App) extractCBRProgress(archivePath, destination, comicID string, progress progressFunc) ([]extractedPage, error) {
	rr, err := rardecode.OpenReader(archivePath, rardecode.MaxDictionarySize(a.config.MaxFile))
	if err != nil {
		return nil, errors.New("The uploaded file is not a valid RAR archive.")
	}
	defer rr.Close()
	staging := destination + "-staging"
	if err := os.MkdirAll(staging, 0o750); err != nil {
		return nil, fmt.Errorf("create page storage: %w", err)
	}
	defer os.RemoveAll(staging)

	var candidates []stagedPage
	var total int64
	entries := 0
	for {
		header, err := rr.Next()
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return nil, errors.New("The RAR archive is malformed or uses an unsupported feature.")
		}
		entries++
		if entries > a.config.MaxEntries {
			return nil, errors.New("The archive contains too many entries.")
		}
		clean, ok := safeArchivePath(header.Name)
		if !ok {
			return nil, errors.New("The archive contains an unsafe path.")
		}
		if header.Encrypted || header.HeaderEncrypted {
			return nil, errors.New("Encrypted archives are not supported.")
		}
		if header.IsDir || ignoredEntry(clean) || !supportedExtension(filepath.Ext(clean)) {
			continue
		}
		if !header.UnKnownSize && header.UnPackedSize > a.config.MaxFile {
			return nil, errors.New("An archive entry is too large.")
		}
		path := filepath.Join(staging, fmt.Sprintf("%04d%s", len(candidates)+1, strings.ToLower(filepath.Ext(clean))))
		written, err := copyLimitedFile(path, rr, a.config.MaxFile)
		if err != nil {
			return nil, errors.New("An archive entry could not be extracted.")
		}
		total += written
		if total > a.config.MaxExtracted {
			return nil, errors.New("The extracted archive is too large.")
		}
		candidates = append(candidates, stagedPage{original: clean, path: path})
		progress(5+70*entries/max(1, a.config.MaxEntries), fmt.Sprintf("extracting page %d", len(candidates)))
	}
	if len(candidates) == 0 {
		return nil, errors.New("The archive does not contain supported page images.")
	}
	sort.SliceStable(candidates, func(i, j int) bool { return naturalLess(candidates[i].original, candidates[j].original) })
	if err := os.MkdirAll(destination, 0o750); err != nil {
		return nil, fmt.Errorf("create page storage: %w", err)
	}
	pages := make([]extractedPage, 0, len(candidates))
	for index, candidate := range candidates {
		ext := strings.ToLower(filepath.Ext(candidate.path))
		name := fmt.Sprintf("%04d%s", index+1, ext)
		output := filepath.Join(destination, name)
		if err := os.Rename(candidate.path, output); err != nil {
			return nil, errors.New("An extracted page could not be stored.")
		}
		page, err := inspectPage(output, candidate.original, index+1, filepath.Join("comics", comicID, "pages", name))
		if err != nil {
			return nil, err
		}
		pages = append(pages, page)
		progress(75+15*(index+1)/len(candidates), fmt.Sprintf("inspecting page %d of %d", index+1, len(candidates)))
	}
	return pages, nil
}

func (a *App) renderPDF(ctx context.Context, pdfPath, destination, comicID string, progress progressFunc) ([]extractedPage, error) {
	renderer, err := exec.LookPath("pdftocairo")
	if err != nil {
		return nil, errPDFRendererUnavailable
	}
	pdfinfo, err := exec.LookPath("pdfinfo")
	if err != nil {
		return nil, errPDFRendererUnavailable
	}
	file, err := os.Open(pdfPath)
	if err != nil {
		return nil, errors.New("The PDF could not be opened.")
	}
	magic := make([]byte, 5)
	_, readErr := io.ReadFull(bufio.NewReader(file), magic)
	file.Close()
	if readErr != nil || string(magic) != "%PDF-" {
		return nil, errors.New("The uploaded file is not a valid PDF.")
	}
	if err := os.MkdirAll(destination, 0o750); err != nil {
		return nil, fmt.Errorf("create page storage: %w", err)
	}
	renderCtx, cancel := context.WithTimeout(ctx, 15*time.Minute)
	defer cancel()
	prefix := filepath.Join(destination, "rendered")
	// pdfinfo must report the page count and every page size before anything is
	// rendered; if it cannot, the import fails closed.
	pageCount, sizes, infoErr := pdfPageInfo(renderCtx, pdfinfo, pdfPath, a.config.MaxEntries)
	if errors.Is(renderCtx.Err(), context.DeadlineExceeded) {
		return nil, errors.New("PDF rendering exceeded the processing time limit.")
	}
	if errors.Is(infoErr, errPDFTooManyPages) {
		return nil, errors.New("The PDF contains too many pages.")
	}
	if infoErr != nil {
		a.logger.Warn("PDF inspection failed", "error", infoErr)
		return nil, errors.New("The PDF is malformed, encrypted, or could not be inspected.")
	}
	if err := pdfPageSizesError(sizes); err != nil {
		return nil, err
	}
	var output []byte
	for page := 1; page <= pageCount; page++ {
		progress(5+80*(page-1)/pageCount, fmt.Sprintf("rendering page %d of %d", page, pageCount))
		command := exec.CommandContext(renderCtx, renderer, "-jpeg", "-singlefile", "-f", strconv.Itoa(page), "-l", strconv.Itoa(page), "-jpegopt", "quality=90", "-r", strconv.Itoa(pdfRenderDPI), pdfPath, fmt.Sprintf("%s-%d", prefix, page))
		pageOutput, commandErr := command.CombinedOutput()
		output = append(output, pageOutput...)
		if commandErr != nil {
			err = commandErr
			break
		}
	}
	if errors.Is(renderCtx.Err(), context.DeadlineExceeded) {
		return nil, errors.New("PDF rendering exceeded the processing time limit.")
	}
	if err != nil {
		a.logger.Warn("PDF rendering failed", "error", err, "output", truncate(string(output), 500))
		return nil, errors.New("The PDF is malformed, encrypted, or could not be rendered.")
	}
	matches, err := filepath.Glob(prefix + "-*.jpg")
	if err != nil || len(matches) == 0 {
		return nil, errors.New("The PDF does not contain renderable pages.")
	}
	if len(matches) > a.config.MaxEntries {
		return nil, errors.New("The PDF contains too many pages.")
	}
	sort.SliceStable(matches, func(i, j int) bool { return naturalLess(matches[i], matches[j]) })
	var total int64
	pages := make([]extractedPage, 0, len(matches))
	for index, rendered := range matches {
		info, err := os.Stat(rendered)
		if err != nil || info.Size() > a.config.MaxFile {
			return nil, errors.New("A rendered PDF page is too large.")
		}
		total += info.Size()
		if total > a.config.MaxExtracted {
			return nil, errors.New("The rendered PDF is too large.")
		}
		name := fmt.Sprintf("%04d.jpg", index+1)
		outputPath := filepath.Join(destination, name)
		if err := os.Rename(rendered, outputPath); err != nil {
			return nil, errors.New("A rendered PDF page could not be stored.")
		}
		page, err := inspectPage(outputPath, fmt.Sprintf("PDF page %d", index+1), index+1, filepath.Join("comics", comicID, "pages", name))
		if err != nil {
			return nil, err
		}
		pages = append(pages, page)
		progress(85+5*(index+1)/len(matches), fmt.Sprintf("inspecting page %d of %d", index+1, len(matches)))
	}
	return pages, nil
}

var errPDFTooManyPages = errors.New("PDF page count exceeds the limit")

// pdfPageInfo runs pdfinfo once for the page count and, when it is within
// maxPages, again for every page size.
func pdfPageInfo(ctx context.Context, pdfinfo, path string, maxPages int) (int, string, error) {
	output, err := exec.CommandContext(ctx, pdfinfo, path).Output()
	if err != nil {
		return 0, "", fmt.Errorf("pdfinfo: %w", err)
	}
	pageCount := 0
	for _, line := range strings.Split(string(output), "\n") {
		if key, value, ok := strings.Cut(line, ":"); ok && strings.EqualFold(strings.TrimSpace(key), "Pages") {
			pageCount, _ = strconv.Atoi(strings.TrimSpace(value))
		}
	}
	if pageCount <= 0 {
		return 0, "", errors.New("pdfinfo did not report a page count")
	}
	if pageCount > maxPages {
		return 0, "", errPDFTooManyPages
	}
	sizes, err := exec.CommandContext(ctx, pdfinfo, "-f", "1", "-l", strconv.Itoa(pageCount), path).Output()
	if err != nil {
		return 0, "", fmt.Errorf("pdfinfo page sizes: %w", err)
	}
	if reported := pdfReportedPageSizes(string(sizes)); reported != pageCount {
		return 0, "", fmt.Errorf("pdfinfo reported %d page sizes for %d pages", reported, pageCount)
	}
	return pageCount, string(sizes), nil
}

func pdfReportedPageSizes(pdfinfoOutput string) int {
	count := 0
	for _, line := range strings.Split(pdfinfoOutput, "\n") {
		var page int
		var width, height float64
		if _, err := fmt.Sscanf(strings.TrimSpace(line), "Page %d size: %g x %g pts", &page, &width, &height); err == nil {
			count++
		}
	}
	return count
}

func pdfPageSizesError(pdfinfoOutput string) error {
	for _, line := range strings.Split(pdfinfoOutput, "\n") {
		var page int
		var widthPoints, heightPoints float64
		if _, err := fmt.Sscanf(strings.TrimSpace(line), "Page %d size: %g x %g pts", &page, &widthPoints, &heightPoints); err != nil {
			continue
		}
		width := int(math.Ceil(widthPoints * pdfRenderDPI / 72))
		height := int(math.Ceil(heightPoints * pdfRenderDPI / 72))
		if err := checkPageDimensions(fmt.Sprintf("PDF page %d", page), width, height); err != nil {
			return err
		}
	}
	return nil
}

func copyLimitedFile(path string, source io.Reader, limit int64) (int64, error) {
	output, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o640)
	if err != nil {
		return 0, err
	}
	written, copyErr := io.Copy(output, io.LimitReader(source, limit+1))
	closeErr := output.Close()
	if copyErr != nil {
		return written, copyErr
	}
	if closeErr != nil {
		return written, closeErr
	}
	if written > limit {
		return written, errors.New("file exceeds limit")
	}
	return written, nil
}

func inspectPage(path, original string, number int, storedPath string) (extractedPage, error) {
	file, err := os.Open(path)
	if err != nil {
		return extractedPage{}, errors.New("An extracted image could not be opened.")
	}
	config, format, decodeErr := image.DecodeConfig(file)
	file.Close()
	if decodeErr != nil {
		return extractedPage{}, fmt.Errorf("%s is not a valid image", original)
	}
	if err := checkPageDimensions(original, config.Width, config.Height); err != nil {
		return extractedPage{}, err
	}
	mediaType := map[string]string{"jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif"}[format]
	if mediaType == "" {
		return extractedPage{}, fmt.Errorf("%s uses an unsupported image format", original)
	}
	return extractedPage{Number: number, Width: config.Width, Height: config.Height, MediaType: mediaType, path: storedPath}, nil
}

func truncate(value string, maximum int) string {
	value = strings.TrimSpace(value)
	if len(value) <= maximum {
		return value
	}
	return value[:maximum]
}
