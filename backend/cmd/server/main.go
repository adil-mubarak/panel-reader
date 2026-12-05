package main

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"

	"panel-reader/backend/internal/app"
)

func main() {
	logger := slog.New(slog.NewTextHandler(os.Stdout, nil))
	storageRoot := envOr("PANEL_READER_STORAGE", "../storage")
	databasePath := envOr("PANEL_READER_DATABASE", filepath.Join(storageRoot, "panel-reader.db"))
	detectorTimeout := envDuration("PANEL_READER_AI_TIMEOUT", 2*time.Minute, logger)
	importTimeout := envDuration("PANEL_READER_IMPORT_TIMEOUT", 2*time.Hour, logger)

	application, err := app.New(app.Config{
		StorageRoot:                    storageRoot,
		DatabasePath:                   databasePath,
		MaxUpload:                      1 << 30,
		MaxEntries:                     2000,
		MaxExtracted:                   4 << 30,
		MaxFile:                        100 << 20,
		PanelDetectorURL:               os.Getenv("PANEL_READER_AI_URL"),
		PanelDetectorTimeout:           detectorTimeout,
		ImportTimeout:                  importTimeout,
		PanelDetectorRoot:              os.Getenv("PANEL_READER_AI_STORAGE_ROOT"),
		DetectionConfidenceThreshold:   envFloat("PANEL_READER_DETECTION_CONFIDENCE", .25, logger),
		DetectionReliableConfidence:    envFloat("PANEL_READER_DETECTION_RELIABLE_CONFIDENCE", .55, logger),
		DetectionMinCoverage:           envFloat("PANEL_READER_DETECTION_MIN_COVERAGE", .35, logger),
		DetectionMaxOverlap:            envFloat("PANEL_READER_DETECTION_MAX_OVERLAP", .35, logger),
		DetectionPolygonRectangularity: envFloat("PANEL_READER_POLYGON_RECTANGULARITY", .9, logger),
		AllowedHosts:                   envHostList("PANEL_READER_ALLOWED_HOSTS", logger),
		AllowedOrigins:                 envList("PANEL_READER_ALLOWED_ORIGINS"),
	}, logger)
	if err != nil {
		logger.Error("initialize application", "error", err)
		os.Exit(1)
	}
	defer application.Close()

	server := &http.Server{
		Addr:              envOr("PANEL_READER_ADDR", "127.0.0.1:8080"),
		Handler:           application.Handler(),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       20 * time.Minute,
		WriteTimeout:      20 * time.Minute,
		IdleTimeout:       60 * time.Second,
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	go func() {
		logger.Info("server listening", "address", server.Addr)
		if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			logger.Error("serve", "error", err)
			stop()
		}
	}()

	<-ctx.Done()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := server.Shutdown(shutdownCtx); err != nil {
		logger.Error("shutdown", "error", err)
	}
}

func envFloat(name string, fallback float64, logger *slog.Logger) float64 {
	value := os.Getenv(name)
	if value == "" {
		return fallback
	}
	parsed, err := strconv.ParseFloat(value, 64)
	if err != nil || parsed <= 0 || parsed > 1 {
		logger.Warn("invalid float environment variable", "name", name, "value", value)
		return fallback
	}
	return parsed
}

func envDuration(name string, fallback time.Duration, logger *slog.Logger) time.Duration {
	value := os.Getenv(name)
	if value == "" {
		return fallback
	}
	duration, err := time.ParseDuration(value)
	if err != nil || duration <= 0 {
		logger.Warn("invalid duration environment variable", "name", name, "value", value)
		return fallback
	}
	return duration
}

func envOr(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}

// envList splits a comma-separated environment variable into trimmed, non-empty
// entries. The application validates and normalizes them.
func envList(name string) []string {
	var values []string
	for _, entry := range strings.Split(os.Getenv(name), ",") {
		if entry = strings.TrimSpace(entry); entry != "" {
			values = append(values, entry)
		}
	}
	return values
}

// envHostList parses a comma-separated list of extra hostnames (no scheme or
// path; a port is ignored) that the server accepts in the Host header. Browser
// origins are configured separately with PANEL_READER_ALLOWED_ORIGINS.
func envHostList(name string, logger *slog.Logger) []string {
	var hosts []string
	for _, entry := range strings.Split(os.Getenv(name), ",") {
		entry = strings.TrimSpace(entry)
		if entry == "" {
			continue
		}
		if strings.ContainsAny(entry, "/*@ ") {
			logger.Warn("ignoring invalid host in environment variable", "name", name, "value", entry)
			continue
		}
		if host, _, err := net.SplitHostPort(entry); err == nil {
			entry = host // hosts match on any port
		}
		hosts = append(hosts, entry)
	}
	return hosts
}
