// Experimental OMI test node built on Khatru (fiatjaf.com/nostr/khatru).
// Not production code. Purpose: verify NIP-77 interoperability with strfry,
// NIP-50 search through the existing bleve eventstore, and how much policy
// can be expressed through Khatru hooks.
//
// Usage: khatru-node -addr 127.0.0.1:7781 -db ./data/d -limit 500 [-search]
package main

import (
	"context"
	"flag"
	"fmt"
	"iter"
	"log"
	"net/http"
	"os"
	"path/filepath"

	"fiatjaf.com/nostr"
	"fiatjaf.com/nostr/eventstore/bleve"
	"fiatjaf.com/nostr/eventstore/lmdb"
	"fiatjaf.com/nostr/khatru"
	"github.com/pemistahl/lingua-go"
)

func main() {
	addr := flag.String("addr", "127.0.0.1:7781", "listen address")
	dbPath := flag.String("db", "./khatru-db", "data directory")
	limit := flag.Int("limit", 500, "maxQueryLimit passed to UseEventstore (negentropy sees limit*20)")
	allowDeletes := flag.Bool("allow-nip09", false, "accept NIP-09 kind 5 deletion requests")
	search := flag.Bool("search", false, "enable NIP-50 search via the bleve eventstore")
	flag.Parse()

	lmdbPath := filepath.Join(*dbPath, "lmdb")
	if err := os.MkdirAll(lmdbPath, 0o755); err != nil {
		log.Fatal(err)
	}
	db := &lmdb.LMDBBackend{Path: lmdbPath}
	if err := db.Init(); err != nil {
		log.Fatal(err)
	}
	defer db.Close()

	relay := khatru.NewRelay()
	relay.Info.Name = "omi-khatru-experiment"
	relay.Negentropy = true
	relay.UseEventstore(db, *limit)

	if *search {
		idx := &bleve.BleveBackend{
			Path:           filepath.Join(*dbPath, "bleve"),
			RawEventStore:  db,
			IndexableKinds: []nostr.Kind{2003},
			Languages:      []lingua.Language{lingua.English},
		}
		if err := idx.Init(); err != nil {
			log.Fatal(err)
		}
		defer idx.Close()
		relay.Info.SupportedNIPs = append(relay.Info.SupportedNIPs, 50)

		baseQuery, baseStore := relay.QueryStored, relay.StoreEvent
		relay.QueryStored = func(ctx context.Context, f nostr.Filter) iter.Seq[nostr.Event] {
			if f.Search != "" {
				return idx.QueryEvents(f, *limit)
			}
			return baseQuery(ctx, f)
		}
		relay.StoreEvent = func(ctx context.Context, evt nostr.Event) error {
			if err := baseStore(ctx, evt); err != nil {
				return err
			}
			return idx.SaveEvent(evt)
		}
	}

	// Pilot admission policy: OMI pilot kinds only, bounded size,
	// and (by default) no NIP-09 deletions so append-only semantics hold.
	allowed := map[nostr.Kind]bool{2003: true, 7864: true, 1985: true}
	relay.OnEvent = func(ctx context.Context, evt nostr.Event) (bool, string) {
		if evt.Kind == 5 && !*allowDeletes {
			return true, "blocked: OMI test node does not process NIP-09 deletions"
		}
		if evt.Kind != 5 && !allowed[evt.Kind] {
			return true, fmt.Sprintf("blocked: kind %d not accepted", evt.Kind)
		}
		if len(evt.Content) > 48*1024 || len(evt.Tags) > 256 {
			return true, "invalid: event too large"
		}
		return false, ""
	}

	log.Printf("khatru node on ws://%s db=%s limit=%d (negentropy cap %d) search=%v", *addr, *dbPath, *limit, *limit*20, *search)
	log.Fatal(http.ListenAndServe(*addr, relay))
}
