package app

import (
	"io"
	"net/http"
	"net/http/httptest"
)

// newLocalRequest builds a request as the Vite proxy or a local client sends
// it: a loopback Host and, for requests with a body, a JSON content type.
// Tests that need other headers override them after construction.
func newLocalRequest(method, target string, body io.Reader) *http.Request {
	request := httptest.NewRequest(method, target, body)
	request.Host = "127.0.0.1:8080"
	if body != nil {
		request.Header.Set("Content-Type", "application/json")
	}
	return request
}
