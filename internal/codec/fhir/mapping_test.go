package fhir_test

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/miyako/mllp/internal/codec/fhir"
	"github.com/miyako/mllp/internal/hl7/er7"
)

func parseHL7(t *testing.T, raw string) *er7.Message {
	t.Helper()
	norm := strings.ReplaceAll(raw, "\n", "\r")
	msg, err := er7.Parse([]byte(norm))
	if err != nil {
		t.Fatalf("er7.Parse: %v", err)
	}
	return msg
}

func TestMapADTA01_Patient(t *testing.T) {
	raw := "MSH|^~\\&|HIS|CENTRAL|LAB|PATH|20261117100000||ADT^A01|MSG001|P|2.5.1\n" +
		"PID|1||12345^^^MRN||Doe^John^A||19800101|M|||123 Main St^^Springfield^IL^62701^USA\n" +
		"PV1|1|I|CCU^101^A\n"
	msg := parseHL7(t, raw)

	result, err := fhir.Map(msg)
	if err != nil {
		t.Fatalf("Map: %v", err)
	}
	if result.FHIRVersion != "R4" {
		t.Errorf("FHIRVersion: got %q", result.FHIRVersion)
	}
	if result.Bundle.ResourceType != "Bundle" {
		t.Errorf("Bundle.resourceType: got %q", result.Bundle.ResourceType)
	}

	// Find Patient entry.
	var patient map[string]any
	for _, e := range result.Bundle.Entry {
		if rt, _ := e.Resource["resourceType"].(string); rt == "Patient" {
			patient = e.Resource
			break
		}
	}
	if patient == nil {
		t.Fatal("no Patient resource in Bundle")
	}
	if patient["id"] != "patient-1" {
		t.Errorf("Patient.id: got %v", patient["id"])
	}
	if patient["birthDate"] != "1980-01-01" {
		t.Errorf("Patient.birthDate: got %v", patient["birthDate"])
	}
	if patient["gender"] != "male" {
		t.Errorf("Patient.gender: got %v", patient["gender"])
	}
	name, _ := patient["name"].([]map[string]any)
	if len(name) == 0 {
		t.Fatal("Patient.name empty")
	}
	if name[0]["family"] != "Doe" {
		t.Errorf("Patient.name[0].family: got %v", name[0]["family"])
	}
}

func TestMapADTA01_Encounter(t *testing.T) {
	raw := "MSH|^~\\&|HIS|CENTRAL|LAB|PATH|20261117100000||ADT^A01|MSG001|P|2.5.1\n" +
		"PID|1||12345^^^MRN||Doe^John||19800101|M\n" +
		"PV1|1|I|CCU^101^A\n"
	msg := parseHL7(t, raw)

	result, err := fhir.Map(msg)
	if err != nil {
		t.Fatal(err)
	}

	var encounter map[string]any
	for _, e := range result.Bundle.Entry {
		if rt, _ := e.Resource["resourceType"].(string); rt == "Encounter" {
			encounter = e.Resource
			break
		}
	}
	if encounter == nil {
		t.Fatal("no Encounter resource in Bundle")
	}
	cls, _ := encounter["class"].(map[string]any)
	if cls["code"] != "IMP" {
		t.Errorf("Encounter.class.code: got %v", cls["code"])
	}
}

func TestMapORUR01_Observations(t *testing.T) {
	raw := "MSH|^~\\&|LAB|PATH|HIS|CENTRAL|20261117110000||ORU^R01|RES001|P|2.5.1\n" +
		"PID|1||99999^^^MRN||Smith^Jane||19901215|F\n" +
		"OBR|1||LAB001|CBC^Complete Blood Count|||20261117110000\n" +
		"OBX|1|NM|WBC^White Blood Cell Count||7.5|10*3/uL|4.5-11.0|N|||F\n" +
		"OBX|2|ST|NOTE||All values within range||||||F\n"
	msg := parseHL7(t, raw)

	result, err := fhir.Map(msg)
	if err != nil {
		t.Fatal(err)
	}

	var obsList []map[string]any
	for _, e := range result.Bundle.Entry {
		if rt, _ := e.Resource["resourceType"].(string); rt == "Observation" {
			obsList = append(obsList, e.Resource)
		}
	}
	if len(obsList) != 2 {
		t.Fatalf("expected 2 Observations, got %d", len(obsList))
	}

	// First OBX is numeric.
	obs1 := obsList[0]
	vq, _ := obs1["valueQuantity"].(map[string]any)
	if vq == nil || vq["value"] != "7.5" {
		t.Errorf("OBX-1 valueQuantity: got %v", obs1["valueQuantity"])
	}

	// Second OBX is string.
	obs2 := obsList[1]
	if obs2["valueString"] != "All values within range" {
		t.Errorf("OBX-2 valueString: got %v", obs2["valueString"])
	}
}

func TestMapUnsupportedMessageType(t *testing.T) {
	raw := "MSH|^~\\&|A|B|C|D|20260101||BAR^P01|ID1|P|2.5.1\nPID|1||111\n"
	msg := parseHL7(t, raw)

	result, err := fhir.Map(msg)
	if err != nil {
		t.Fatal(err)
	}
	if result.Coverage != "none" {
		t.Errorf("Coverage: got %q want %q", result.Coverage, "none")
	}
	if len(result.Unmapped) == 0 {
		t.Error("expected unmapped fields for unsupported message type")
	}
}

func TestMapCoveragePartialOnZSegment(t *testing.T) {
	raw := "MSH|^~\\&|HIS|CENTRAL|LAB|PATH|20261117||ADT^A01|MSG001|P|2.5.1\n" +
		"PID|1||12345^^^MRN||Doe^John||19800101|M\n" +
		"ZPD|1|custom-partner-data\n"
	msg := parseHL7(t, raw)

	result, err := fhir.Map(msg)
	if err != nil {
		t.Fatal(err)
	}
	if result.Coverage != "partial" {
		t.Errorf("Coverage: got %q want partial (Z-segment should trigger partial coverage)", result.Coverage)
	}
	var zFound bool
	for _, u := range result.Unmapped {
		if u.Field == "ZPD" && u.Reason == fhir.ReasonZSegment {
			zFound = true
		}
	}
	if !zFound {
		t.Error("ZPD segment not listed in unmapped")
	}
}

func TestMapResultMarshalable(t *testing.T) {
	raw := "MSH|^~\\&|HIS|CENTRAL|LAB|PATH|20261117||ADT^A01|MSG001|P|2.5.1\n" +
		"PID|1||12345^^^MRN||Doe^John||19800101|M\n"
	msg := parseHL7(t, raw)

	result, err := fhir.Map(msg)
	if err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(result)
	if err != nil {
		t.Fatalf("json.Marshal: %v", err)
	}
	if len(b) == 0 {
		t.Error("empty JSON output")
	}
}
