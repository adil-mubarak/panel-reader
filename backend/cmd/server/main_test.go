package main

import (
	"io"
	"log/slog"
	"reflect"
	"testing"
)

func TestEnvHostListParsesCommaSeparatedHostnames(t *testing.T) {
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	t.Setenv("PANEL_READER_ALLOWED_HOSTS", " reader.lan, ,[fd00::5],http://evil.example,*.lan,user@host,10.0.0.5,reader.lan:8080 ")
	got := envHostList("PANEL_READER_ALLOWED_HOSTS", logger)
	want := []string{"reader.lan", "[fd00::5]", "10.0.0.5", "reader.lan"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("envHostList = %#v, want %#v", got, want)
	}
	t.Setenv("PANEL_READER_ALLOWED_HOSTS", "")
	if got := envHostList("PANEL_READER_ALLOWED_HOSTS", logger); len(got) != 0 {
		t.Fatalf("empty envHostList = %#v", got)
	}
}
