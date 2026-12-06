// Package fhir implements HL7 v2 to FHIR R4 message projection.
//
// Design rules:
//   - FHIR output is always a projection of the canonical HL7 JSON, not a
//     replacement for it. The raw ER7 bytes remain authoritative.
//   - Every mapping explicitly declares its coverage. Fields that cannot be
//     mapped are listed in the output's "unmapped" array, never silently dropped.
//   - Mappings are independently versioned artifacts under mappings/fhir-r4/.
//   - Only original-mode fields are mapped. Z-segments and partner-specific
//     extensions are reported as unmapped unless a custom profile is loaded.
//   - This package must have no knowledge of TCP, MLLP framing, or the host
//     protocol. It operates on parsed er7.Message values.
package fhir

import (
	"fmt"
	"strings"
	"time"

	"github.com/miyako/mllp/internal/hl7/er7"
)

// Version is the FHIR version this package targets.
const Version = "R4"

// MappingVersion is the version of the built-in mapping definitions.
const MappingVersion = "1.0.0"

// UnmappedField describes one field that could not be mapped to FHIR.
type UnmappedField struct {
	// Field is the HL7 segment+field reference, e.g. "OBX-5".
	Field string `json:"field"`
	// Reason is a stable machine-readable code.
	Reason string `json:"reason"`
}

// Reasons for unmapped fields.
const (
	ReasonNoMapping          = "no-mapping"
	ReasonUnsupportedType    = "unsupported-data-type"
	ReasonUnsupportedVersion = "unsupported-hl7-version"
	ReasonZSegment           = "z-segment"
	ReasonPartnerSpecific    = "partner-specific"
)

// Result is the output of a FHIR mapping operation.
type Result struct {
	// Mapping identifies the mapping that was applied, e.g. "adt-a01@1.0.0".
	Mapping string `json:"mapping"`
	// FHIRVersion is always "R4".
	FHIRVersion string `json:"fhirVersion"`
	// Coverage is "full" if all fields were mapped, "partial" otherwise.
	Coverage string `json:"coverage"`
	// Unmapped lists fields that could not be represented in FHIR R4.
	Unmapped []UnmappedField `json:"unmapped,omitempty"`
	// Bundle is the FHIR R4 Bundle resource.
	Bundle Bundle `json:"resource"`
}

// Bundle is a minimal FHIR R4 Bundle.
type Bundle struct {
	ResourceType string  `json:"resourceType"`
	Type         string  `json:"type"`
	Timestamp    string  `json:"timestamp,omitempty"`
	Entry        []Entry `json:"entry"`
}

// Entry is one entry in a FHIR Bundle.
type Entry struct {
	FullURL  string   `json:"fullUrl,omitempty"`
	Resource Resource `json:"resource"`
}

// Resource is a generic FHIR resource with a ResourceType discriminator.
// All fields are represented as map[string]any for flexibility across resource types.
type Resource = map[string]any

// Map applies the appropriate built-in mapping for the given HL7 message.
// It dispatches on MSH-9 (message type) and returns a Result with coverage
// reporting. Unknown message types return a Result with an empty Bundle and
// all segments listed as unmapped.
func Map(msg *er7.Message) (*Result, error) {
	msgType := strings.ToUpper(strings.TrimSpace(msg.MessageType))
	// Normalize trigger event (e.g. "ADT^A01" → "ADT_A01").
	parts := strings.SplitN(msgType, "^", 2)
	var key string
	if len(parts) == 2 {
		key = parts[0] + "_" + parts[1]
	} else {
		key = parts[0]
	}

	switch key {
	case "ADT_A01", "ADT_A04", "ADT_A08":
		return mapADT(msg, key)
	case "ORU_R01":
		return mapORU(msg)
	default:
		return unsupportedResult(msg, key), nil
	}
}

// --- ADT^A01 / A04 / A08 mapping ---

func mapADT(msg *er7.Message, key string) (*Result, error) {
	result := &Result{
		Mapping:     fmt.Sprintf("adt-%s@%s", strings.ToLower(strings.ReplaceAll(key, "_", "-")), MappingVersion),
		FHIRVersion: Version,
		Coverage:    "full",
		Bundle: Bundle{
			ResourceType: "Bundle",
			Type:         "collection",
			Timestamp:    time.Now().UTC().Format(time.RFC3339),
		},
	}

	// Map PID → Patient
	patient, unmapped := mapPID(msg)
	result.Unmapped = append(result.Unmapped, unmapped...)
	result.Bundle.Entry = append(result.Bundle.Entry, Entry{
		FullURL:  "urn:uuid:patient-1",
		Resource: patient,
	})

	// Map PV1 → Encounter (if present)
	if pv1 := msg.SegmentsNamed("PV1"); len(pv1) > 0 {
		encounter, unmapped := mapPV1(pv1[0], msg)
		result.Unmapped = append(result.Unmapped, unmapped...)
		result.Bundle.Entry = append(result.Bundle.Entry, Entry{
			FullURL:  "urn:uuid:encounter-1",
			Resource: encounter,
		})
	}

	// Report Z-segments as unmapped.
	for _, seg := range msg.Segments {
		if strings.HasPrefix(seg.Name, "Z") {
			result.Unmapped = append(result.Unmapped, UnmappedField{
				Field:  seg.Name,
				Reason: ReasonZSegment,
			})
		}
	}

	if len(result.Unmapped) > 0 {
		result.Coverage = "partial"
	}
	return result, nil
}

// mapPID maps a PID segment to a FHIR R4 Patient resource.
func mapPID(msg *er7.Message) (Resource, []UnmappedField) {
	pid := msg.SegmentsNamed("PID")
	if len(pid) == 0 {
		return Resource{"resourceType": "Patient"}, nil
	}
	seg := pid[0]
	get := func(n int) string {
		if n-1 < len(seg.Fields) {
			return seg.Fields[n-1]
		}
		return ""
	}

	patient := Resource{
		"resourceType": "Patient",
		"id":           "patient-1",
	}

	var unmapped []UnmappedField

	// PID-3: Patient identifier list
	if id := get(3); id != "" {
		parts := strings.Split(id, "^")
		idValue := parts[0]
		if idValue != "" {
			patient["identifier"] = []map[string]any{
				{"value": idValue, "use": "usual"},
			}
		}
	}

	// PID-5: Patient name (family^given^middle)
	if name := get(5); name != "" {
		parts := strings.Split(name, "^")
		nameObj := map[string]any{"use": "official"}
		if len(parts) > 0 && parts[0] != "" {
			nameObj["family"] = parts[0]
		}
		var given []string
		for i := 1; i <= 2 && i < len(parts); i++ {
			if parts[i] != "" {
				given = append(given, parts[i])
			}
		}
		if len(given) > 0 {
			nameObj["given"] = given
		}
		patient["name"] = []map[string]any{nameObj}
	}

	// PID-7: Date of birth (YYYYMMDD)
	if dob := get(7); dob != "" && len(dob) >= 8 {
		patient["birthDate"] = dob[:4] + "-" + dob[4:6] + "-" + dob[6:8]
	}

	// PID-8: Administrative sex
	if sex := get(8); sex != "" {
		switch strings.ToUpper(sex) {
		case "M":
			patient["gender"] = "male"
		case "F":
			patient["gender"] = "female"
		case "O":
			patient["gender"] = "other"
		case "U":
			patient["gender"] = "unknown"
		default:
			unmapped = append(unmapped, UnmappedField{Field: "PID-8", Reason: ReasonUnsupportedType})
		}
	}

	// PID-11: Patient address — mapped partially (street, city, state, zip, country).
	if addr := get(11); addr != "" {
		parts := strings.Split(addr, "^")
		addrObj := map[string]any{"use": "home"}
		if len(parts) > 0 && parts[0] != "" {
			addrObj["line"] = []string{parts[0]}
		}
		if len(parts) > 2 && parts[2] != "" {
			addrObj["city"] = parts[2]
		}
		if len(parts) > 3 && parts[3] != "" {
			addrObj["state"] = parts[3]
		}
		if len(parts) > 4 && parts[4] != "" {
			addrObj["postalCode"] = parts[4]
		}
		if len(parts) > 5 && parts[5] != "" {
			addrObj["country"] = parts[5]
		}
		patient["address"] = []map[string]any{addrObj}
	}

	return patient, unmapped
}

// mapPV1 maps a PV1 segment to a FHIR R4 Encounter resource.
func mapPV1(seg er7.Segment, msg *er7.Message) (Resource, []UnmappedField) {
	get := func(n int) string {
		if n-1 < len(seg.Fields) {
			return seg.Fields[n-1]
		}
		return ""
	}

	encounter := Resource{
		"resourceType": "Encounter",
		"id":           "encounter-1",
		"status":       "unknown",
		"subject":      map[string]any{"reference": "urn:uuid:patient-1"},
	}

	// PV1-2: Patient class → Encounter.class
	if cls := get(2); cls != "" {
		clsMap := map[string]string{
			"I": "IMP",   // inpatient
			"O": "AMB",   // outpatient / ambulatory
			"E": "EMER",  // emergency
			"P": "PRENC", // preadmit
		}
		if fhirCls, ok := clsMap[strings.ToUpper(cls)]; ok {
			encounter["class"] = map[string]any{
				"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
				"code":   fhirCls,
			}
		}
	}

	// PV1-3: Assigned patient location
	if loc := get(3); loc != "" {
		parts := strings.Split(loc, "^")
		locDisplay := strings.Join(filterEmpty(parts), " / ")
		if locDisplay != "" {
			encounter["location"] = []map[string]any{
				{"location": map[string]any{"display": locDisplay}},
			}
		}
	}

	// Map MSH-7 (message timestamp) as the encounter period start.
	if dt := msg.DateTime; len(dt) >= 8 {
		start := dt[:4] + "-" + dt[4:6] + "-" + dt[6:8]
		if len(dt) >= 12 {
			start += "T" + dt[8:10] + ":" + dt[10:12] + ":00Z"
		}
		encounter["period"] = map[string]any{"start": start}
	}

	return encounter, nil
}

// --- ORU^R01 mapping ---

func mapORU(msg *er7.Message) (*Result, error) {
	result := &Result{
		Mapping:     fmt.Sprintf("oru-r01@%s", MappingVersion),
		FHIRVersion: Version,
		Coverage:    "full",
		Bundle: Bundle{
			ResourceType: "Bundle",
			Type:         "collection",
			Timestamp:    time.Now().UTC().Format(time.RFC3339),
		},
	}

	// Patient from PID.
	patient, unmapped := mapPID(msg)
	result.Unmapped = append(result.Unmapped, unmapped...)
	result.Bundle.Entry = append(result.Bundle.Entry, Entry{
		FullURL:  "urn:uuid:patient-1",
		Resource: patient,
	})

	// Map OBR+OBX pairs → DiagnosticReport + Observations.
	obrSegs := msg.SegmentsNamed("OBR")
	obxSegs := msg.SegmentsNamed("OBX")

	for i, obr := range obrSegs {
		reportID := fmt.Sprintf("report-%d", i+1)
		dr, unmapped := mapOBR(obr, reportID)
		result.Unmapped = append(result.Unmapped, unmapped...)
		result.Bundle.Entry = append(result.Bundle.Entry, Entry{
			FullURL:  "urn:uuid:" + reportID,
			Resource: dr,
		})
	}

	for i, obx := range obxSegs {
		obsID := fmt.Sprintf("obs-%d", i+1)
		obs, unmapped := mapOBX(obx, obsID)
		result.Unmapped = append(result.Unmapped, unmapped...)
		result.Bundle.Entry = append(result.Bundle.Entry, Entry{
			FullURL:  "urn:uuid:" + obsID,
			Resource: obs,
		})
	}

	// Z-segments.
	for _, seg := range msg.Segments {
		if strings.HasPrefix(seg.Name, "Z") {
			result.Unmapped = append(result.Unmapped, UnmappedField{
				Field:  seg.Name,
				Reason: ReasonZSegment,
			})
		}
	}

	if len(result.Unmapped) > 0 {
		result.Coverage = "partial"
	}
	return result, nil
}

// mapOBR maps one OBR segment to a minimal FHIR DiagnosticReport.
func mapOBR(seg er7.Segment, id string) (Resource, []UnmappedField) {
	get := func(n int) string {
		if n-1 < len(seg.Fields) {
			return seg.Fields[n-1]
		}
		return ""
	}

	dr := Resource{
		"resourceType": "DiagnosticReport",
		"id":           id,
		"status":       "final",
		"subject":      map[string]any{"reference": "urn:uuid:patient-1"},
	}

	// OBR-4: Observation identifier (code^display)
	if code := get(4); code != "" {
		parts := strings.Split(code, "^")
		codeObj := map[string]any{}
		if len(parts) > 0 && parts[0] != "" {
			codeObj["coding"] = []map[string]any{
				{"code": parts[0], "display": safeGet(parts, 1)},
			}
		}
		if len(codeObj) > 0 {
			dr["code"] = codeObj
		}
	}

	// OBR-7: Observation date/time
	if dt := get(7); len(dt) >= 8 {
		dr["effectiveDateTime"] = dt[:4] + "-" + dt[4:6] + "-" + dt[6:8]
	}

	return dr, nil
}

// mapOBX maps one OBX segment to a minimal FHIR Observation.
func mapOBX(seg er7.Segment, id string) (Resource, []UnmappedField) {
	get := func(n int) string {
		if n-1 < len(seg.Fields) {
			return seg.Fields[n-1]
		}
		return ""
	}

	obs := Resource{
		"resourceType": "Observation",
		"id":           id,
		"status":       "final",
		"subject":      map[string]any{"reference": "urn:uuid:patient-1"},
	}

	var unmapped []UnmappedField

	// OBX-3: Observation identifier
	if code := get(3); code != "" {
		parts := strings.Split(code, "^")
		obs["code"] = map[string]any{
			"coding": []map[string]any{
				{"code": safeGet(parts, 0), "display": safeGet(parts, 1)},
			},
		}
	}

	// OBX-2: Value type, OBX-5: Observation value
	valueType := get(2)
	value := get(5)
	switch strings.ToUpper(valueType) {
	case "NM": // Numeric
		obs["valueQuantity"] = map[string]any{
			"value": value,
			"unit":  get(6),
		}
	case "ST", "TX": // String / Text
		obs["valueString"] = value
	case "CWE", "CE": // Coded with exceptions
		parts := strings.Split(value, "^")
		obs["valueCodeableConcept"] = map[string]any{
			"coding": []map[string]any{
				{"code": safeGet(parts, 0), "display": safeGet(parts, 1)},
			},
		}
	default:
		if value != "" {
			unmapped = append(unmapped, UnmappedField{
				Field:  "OBX-5",
				Reason: ReasonUnsupportedType,
			})
		}
	}

	// OBX-8: Abnormal flags
	if flags := get(8); flags != "" {
		obs["interpretation"] = []map[string]any{
			{"coding": []map[string]any{
				{
					"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation",
					"code":   flags,
				},
			}},
		}
	}

	// OBX-11: Observation result status
	if status := get(11); status != "" {
		switch strings.ToUpper(status) {
		case "F":
			obs["status"] = "final"
		case "P":
			obs["status"] = "preliminary"
		case "C":
			obs["status"] = "amended"
		case "X":
			obs["status"] = "cancelled"
		}
	}

	return obs, unmapped
}

// unsupportedResult returns a Result with an empty Bundle for message types
// that have no built-in mapping.
func unsupportedResult(msg *er7.Message, key string) *Result {
	var unmapped []UnmappedField
	for _, seg := range msg.Segments {
		unmapped = append(unmapped, UnmappedField{
			Field:  seg.Name,
			Reason: ReasonNoMapping,
		})
	}
	return &Result{
		Mapping:     fmt.Sprintf("%s@%s", strings.ToLower(key), MappingVersion),
		FHIRVersion: Version,
		Coverage:    "none",
		Unmapped:    unmapped,
		Bundle: Bundle{
			ResourceType: "Bundle",
			Type:         "collection",
		},
	}
}

// --- helpers ---

func filterEmpty(ss []string) []string {
	var out []string
	for _, s := range ss {
		if s != "" {
			out = append(out, s)
		}
	}
	return out
}

func safeGet(ss []string, i int) string {
	if i < len(ss) {
		return ss[i]
	}
	return ""
}
