package app

import (
	"mime"
	"net"
	"net/http"
	"net/url"
	"strings"
)

// loopbackHosts are always accepted in the Host header, on any port.
var loopbackHosts = []string{"127.0.0.1", "localhost", "::1"}

// defaultAllowedOrigins are the local Vite dev-server origins. They are the
// only browser origins allowed to send mutating requests unless
// Config.AllowedOrigins adds more.
var defaultAllowedOrigins = []string{"http://localhost:5173", "http://127.0.0.1:5173"}

// normalizeOrigin returns the canonical scheme://host[:port] form of an origin,
// dropping default ports, or false if the value is not a plain http(s) origin.
func normalizeOrigin(value string) (string, bool) {
	parsed, err := url.Parse(strings.TrimSpace(value))
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Hostname() == "" ||
		parsed.User != nil || (parsed.Path != "" && parsed.Path != "/") || parsed.RawQuery != "" || parsed.Fragment != "" || parsed.Opaque != "" {
		return "", false
	}
	scheme, host, port := strings.ToLower(parsed.Scheme), strings.ToLower(parsed.Hostname()), parsed.Port()
	if (scheme == "http" && port == "80") || (scheme == "https" && port == "443") {
		port = ""
	}
	if strings.Contains(host, ":") {
		host = "[" + host + "]"
	}
	if port != "" {
		host += ":" + port
	}
	return scheme + "://" + host, true
}

func (a *App) allowedOrigins() map[string]bool {
	allowed := make(map[string]bool, len(defaultAllowedOrigins)+len(a.config.AllowedOrigins))
	for _, origin := range append(append([]string{}, defaultAllowedOrigins...), a.config.AllowedOrigins...) {
		normalized, ok := normalizeOrigin(origin)
		if !ok {
			a.logger.Warn("ignoring invalid allowed origin", "origin", origin)
			continue
		}
		allowed[normalized] = true
	}
	return allowed
}

// normalizeHostname lowercases a hostname and strips IPv6 brackets so that
// "[::1]" and "::1" compare equal.
func normalizeHostname(host string) string {
	return strings.ToLower(strings.TrimSuffix(strings.TrimPrefix(strings.TrimSpace(host), "["), "]"))
}

// requestHostname returns the hostname of a Host header value without its port.
func requestHostname(hostHeader string) string {
	if host, _, err := net.SplitHostPort(hostHeader); err == nil {
		return normalizeHostname(host)
	}
	return normalizeHostname(hostHeader)
}

func (a *App) allowedHostnames() map[string]bool {
	allowed := make(map[string]bool, len(loopbackHosts)+len(a.config.AllowedHosts))
	for _, host := range loopbackHosts {
		allowed[host] = true
	}
	for _, host := range a.config.AllowedHosts {
		if host = normalizeHostname(host); host != "" {
			allowed[host] = true
		}
	}
	return allowed
}

func safeMethod(method string) bool {
	return method == http.MethodGet || method == http.MethodHead || method == http.MethodOptions
}

// requestGuard rejects requests that were not addressed to this local server
// (DNS rebinding) and unsafe requests sent by a page from another origin (CSRF).
// Loopback hostnames are always allowed as Host; Config.AllowedHosts adds
// hostnames for deliberate non-loopback deployments. Unsafe requests that carry
// an Origin header must come from an exact allowlisted origin (scheme, host, and
// port). Requests without an Origin header, such as curl and same-origin GET
// requests, are not affected by the Origin check.
func (a *App) requestGuard(next http.Handler) http.Handler {
	allowed := a.allowedHostnames()
	origins := a.allowedOrigins()
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if host := requestHostname(r.Host); host == "" || !allowed[host] {
			writeError(w, http.StatusMisdirectedRequest, "invalid_host", "Request host is not allowed.")
			return
		}
		if origin := r.Header.Get("Origin"); origin != "" && !safeMethod(r.Method) {
			if normalized, ok := normalizeOrigin(origin); !ok || !origins[normalized] {
				writeError(w, http.StatusForbidden, "invalid_origin", "Request origin is not allowed.")
				return
			}
		}
		next.ServeHTTP(w, r)
	})
}

// requireJSON rejects bodies that are not declared as application/json. Browsers
// cannot send that content type cross-origin without a CORS preflight.
func requireJSON(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mediaType, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if err != nil || mediaType != "application/json" {
			writeError(w, http.StatusUnsupportedMediaType, "unsupported_media_type", "Content-Type must be application/json.")
			return
		}
		next.ServeHTTP(w, r)
	})
}
