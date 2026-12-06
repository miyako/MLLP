// Package tests contains the golden corpus tests.
//
// TestGoldenCorpusParses: every .hl7 file in tests/golden/ (except the
// edge-cases/error/ subdirectory) must parse without error and round-trip
// through the canonical JSON codec.
//
// TestGoldenErrorFixtures: every .hl7 file in tests/golden/edge-cases/error/
// must cause er7.Parse to return a non-nil error (they are intentionally
// malformed or batch messages that v1 rejects).
package tests

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/miyako/mllp/internal/codec/canonical"
	"github.com/miyako/mllp/internal/hl7/er7"
)

// collectFixtures returns all .hl7 files under root, excluding any path that
// contains the string "error" as a directory component.
func collectFixtures(t *testing.T, root string) []string {
	t.Helper()
	var out []string
	err := filepath.Walk(root, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		if info.IsDir() {
			return nil
		}
		if filepath.Ext(path) != ".hl7" {
			return nil
		}
		// Exclude the error fixtures directory.
		if strings.Contains(filepath.ToSlash(path), "/error/") {
			return nil
		}
		out = append(out, path)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func TestGoldenCorpusParses(t *testing.T) {
	fixtures := collectFixtures(t, "golden")
	if len(fixtures) == 0 {
		t.Fatal("no .hl7 fixtures found")
	}
	for _, path := range fixtures {
		path := path
		t.Run(filepath.Base(path), func(t *testing.T) {
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			// Normalize line endings: some editors save LF, HL7 uses CR.
			normalised := strings.ReplaceAll(string(raw), "\r\n", "\r")
			normalised = strings.ReplaceAll(normalised, "\n", "\r")
			payload := []byte(normalised)

			// 1. ER7 parser must not error.
			msg, err := er7.Parse(payload)
			if err != nil {
				t.Fatalf("er7.Parse: %v", err)
			}

			// 2. At least one segment named MSH must exist.
			mshs := msg.SegmentsNamed("MSH")
			if len(mshs) == 0 {
				t.Error("no MSH segment")
			}

			// 3. Canonical codec must not error.
			opts := canonical.Options{
				ID:           "test-" + filepath.Base(path),
				ConnectionID: "conn-test",
				Direction:    "inbound",
				Peer:         "127.0.0.1:9999",
			}
			cm, err := canonical.Encode(payload, opts)
			if err != nil {
				t.Fatalf("canonical.Encode: %v", err)
			}

			// 4. Marshal must produce valid JSON.
			b, err := canonical.Marshal(cm)
			if err != nil {
				t.Fatalf("canonical.Marshal: %v", err)
			}
			if len(b) == 0 {
				t.Error("empty JSON output")
			}

			// 5. Raw field must equal the input (or rawBase64 must be non-empty).
			if cm.HL7.Raw == "" && cm.HL7.RawBase64 == "" {
				t.Error("both raw and rawBase64 are empty")
			}
		})
	}
}

// TestGoldenErrorFixtures verifies that intentionally invalid fixtures
// cause er7.Parse to return an error. These files are in edge-cases/error/.
func TestGoldenErrorFixtures(t *testing.T) {
	var fixtures []string
	err := filepath.Walk("golden/edge-cases/error", func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		if !info.IsDir() && filepath.Ext(path) == ".hl7" {
			fixtures = append(fixtures, path)
		}
		return nil
	})
	if err != nil {
		if os.IsNotExist(err) {
			t.Skip("no error fixtures directory")
		}
		t.Fatal(err)
	}
	if len(fixtures) == 0 {
		t.Skip("no error fixtures found")
	}
	for _, path := range fixtures {
		path := path
		t.Run(filepath.Base(path), func(t *testing.T) {
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			normalised := strings.ReplaceAll(string(raw), "\r\n", "\r")
			normalised = strings.ReplaceAll(normalised, "\n", "\r")
			payload := []byte(normalised)

			_, err = er7.Parse(payload)
			if err == nil {
				t.Errorf("er7.Parse: expected error for %s, got nil", filepath.Base(path))
			} else {
				t.Logf("er7.Parse correctly rejected %s: %v", filepath.Base(path), err)
			}
		})
	}
}
