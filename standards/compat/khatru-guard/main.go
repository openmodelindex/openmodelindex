// Agent 6 experiment: does an OnRequest count guard turn Khatru's silent
// NIP-77 truncation into an explicit NEG-ERR? Not production code.
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"

	"fiatjaf.com/nostr"
	"fiatjaf.com/nostr/eventstore/lmdb"
	"fiatjaf.com/nostr/khatru"
)

func main() {
	addr := flag.String("addr", "127.0.0.1:18601", "listen address")
	dbPath := flag.String("db", "./db", "lmdb directory")
	limit := flag.Int("limit", 5, "maxQueryLimit (negentropy cap = limit*20)")
	guard := flag.Bool("guard", false, "reject NIP-77 sessions whose filter matches more than the cap")
	flag.Parse()

	os.MkdirAll(*dbPath, 0o755)
	db := &lmdb.LMDBBackend{Path: *dbPath}
	if err := db.Init(); err != nil {
		log.Fatal(err)
	}
	defer db.Close()

	relay := khatru.NewRelay()
	relay.Negentropy = true
	relay.UseEventstore(db, *limit)
	negCap := *limit * 20

	if *guard {
		relay.OnRequest = func(ctx context.Context, f nostr.Filter) (bool, string) {
			if !khatru.IsNegentropySession(ctx) {
				return false, ""
			}
			n, err := db.CountEvents(f)
			if err != nil {
				return true, "error: could not count matching events"
			}
			if int(n) > negCap {
				return true, fmt.Sprintf("blocked: too many query results (%d > %d)", n, negCap)
			}
			return false, ""
		}
	}
	log.Printf("listening %s limit=%d negcap=%d guard=%v", *addr, *limit, negCap, *guard)
	log.Fatal(http.ListenAndServe(*addr, relay))
}
