// Generates N signed synthetic OMI listings (kind 2003) as JSONL for scale tests.
// Not production code. Usage: gen-events -n 100000 -seed 1 > events.jsonl
package main

import (
	"bufio"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"flag"
	"fmt"
	"os"

	"fiatjaf.com/nostr"
)

func main() {
	n := flag.Int("n", 10000, "number of events")
	seed := flag.Int("seed", 1, "seed; same seed and index give the same keys and content")
	start := flag.Int("start", 0, "first index")
	authors := flag.Int("authors", 50, "distinct authors")
	profile := flag.String("profile", "v0", "v0 (original research events) or v0.2 (valid OMI 0.2 pilot listings)")
	flag.Parse()
	keys := make([]nostr.SecretKey, *authors)
	for i := range keys {
		h := sha256.Sum256([]byte(fmt.Sprintf("omi-author-%d-%d", *seed, i)))
		keys[i] = nostr.SecretKey(h)
	}
	w := bufio.NewWriter(os.Stdout)
	defer w.Flush()
	for i := *start; i < *start+*n; i++ {
		b := make([]byte, 8)
		binary.BigEndian.PutUint64(b, uint64(i))
		x := sha256.Sum256(append([]byte("x"), b...))
		v2 := sha256.Sum256(append([]byte("v2"), b...))
		ev := nostr.Event{
			Kind:      2003,
			CreatedAt: nostr.Timestamp(1700000000 + i*37%90000000),
			Content:   fmt.Sprintf("Synthetic test model %d. Not a real model.", i),
			Tags: nostr.Tags{
				{"title", fmt.Sprintf("synthetic-model-%d", i)},
				{"x", hex.EncodeToString(x[:20])},
				{"btmh", "1220" + hex.EncodeToString(v2[:])},
				{"t", "omi-v0"}, {"t", "ai-model"}, {"i", "tcat:ai,model"},
				{"file", "model.safetensors", "1048576", hex.EncodeToString(v2[:])},
				{"license", "Apache-2.0"}, {"format", "safetensors"}, {"size", "1048576"},
			},
		}
		if *profile == "v0.2" {
			ev.Tags = nostr.Tags{
				{"t", "omi-v0.2"}, {"title", fmt.Sprintf("synthetic-model-%d", i)}, {"publisher", "Synthetic Lab"},
				{"r", fmt.Sprintf("https://example.invalid/synthetic/%d", i)}, {"revision", "v1"},
				{"license", "Apache-2.0"}, {"license_url", "https://example.invalid/LICENSE"},
				{"format", "safetensors"}, {"size", "1048576"},
				{"x", hex.EncodeToString(x[:20])}, {"i", "btmh:1220" + hex.EncodeToString(v2[:])},
				{"file", "model.safetensors", "1048576", hex.EncodeToString(v2[:]), "weights"},
				{"files_complete", "true"}, {"i", "sha256:" + hex.EncodeToString(v2[:])},
			}
		}
		if err := ev.Sign(keys[i%*authors]); err != nil {
			panic(err)
		}
		j, _ := ev.MarshalJSON()
		w.Write(j)
		w.WriteByte('\n')
	}
}
