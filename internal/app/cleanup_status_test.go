package app

import (
	"context"
	"testing"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// T84b: an agent gets forbidden on status with cleanup before any input
// validation, and a person through the agent entry gets the same refusal.
func TestStatusCleanupForbiddenForAgentBeforeInputValidation(t *testing.T) {
	h := newHarness(t)
	ctx := context.Background()

	// No idempotency key on purpose: forbidden must win over invalid_input.
	_, err := h.agent.Status(ctx, StatusRequest{Actor: agentActor(), Cleanup: true})
	requireCode(t, err, domain.CodeForbidden, "cleanup")

	// A person going through the agent entry is still an agent.
	_, err = h.agent.Status(ctx, StatusRequest{Actor: personActor(), Cleanup: true})
	requireCode(t, err, domain.CodeForbidden, "cleanup")

	if h.store.countIdempotencyKeys() != 0 {
		t.Error("a forbidden cleanup wrote to the store")
	}
}

// T69: status with cleanup requires an idempotency key from the person.
func TestStatusCleanupRequiresIdempotencyKey(t *testing.T) {
	h := newHarness(t)
	_, err := h.trusted.Status(context.Background(), StatusRequest{Actor: personActor(), Cleanup: true})
	requireCode(t, err, domain.CodeInvalidInput, "idempotency_key")
	if h.store.countIdempotencyKeys() != 0 {
		t.Error("a rejected cleanup stored an idempotency key")
	}
}

// T69: status with cleanup answers complete without a pending flag, and the
// result is idempotent for the same key.
func TestStatusCleanupCompleteWithoutPendingFlag(t *testing.T) {
	h := newHarness(t)
	req := StatusRequest{Actor: personActor(), Cleanup: true, IdempotencyKey: "cleanup-1"}
	first, err := h.trusted.Status(context.Background(), req)
	if err != nil {
		t.Fatalf("Status cleanup = %v", err)
	}
	if first.Cleanup != port.PhysicalCleanupComplete {
		t.Errorf("Cleanup = %q, want complete", first.Cleanup)
	}
	if h.store.countIdempotencyKeys() != 1 {
		t.Errorf("idempotency keys = %d, want 1", h.store.countIdempotencyKeys())
	}
	replay, err := h.trusted.Status(context.Background(), req)
	if err != nil {
		t.Fatalf("Status cleanup replay = %v", err)
	}
	if replay.Cleanup != port.PhysicalCleanupComplete {
		t.Errorf("replayed Cleanup = %q, want complete", replay.Cleanup)
	}
}

// T69: an incomplete cleanup answers incomplete, and a replay with the same
// key retries instead of returning the stale answer.
func TestStatusCleanupReplayRetriesAfterIncomplete(t *testing.T) {
	h := newHarness(t)
	ctx := context.Background()
	// The store keeps the pending flag for one incomplete attempt.
	if err := h.store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.MarkCleanupPending(ctx)
	}); err != nil {
		t.Fatalf("mark pending: %v", err)
	}
	h.store.incomplete = 1

	req := StatusRequest{Actor: personActor(), Cleanup: true, IdempotencyKey: "cleanup-retry"}
	first, err := h.trusted.Status(ctx, req)
	if err != nil {
		t.Fatalf("first cleanup = %v", err)
	}
	if first.Cleanup != port.PhysicalCleanupIncomplete {
		t.Fatalf("first Cleanup = %q, want incomplete", first.Cleanup)
	}

	// Same key: the pending flag is still set, so the retry completes and
	// replaces the stored answer instead of returning incomplete again.
	second, err := h.trusted.Status(ctx, req)
	if err != nil {
		t.Fatalf("replayed cleanup = %v", err)
	}
	if second.Cleanup != port.PhysicalCleanupComplete {
		t.Fatalf("replayed Cleanup = %q, want complete after the retry", second.Cleanup)
	}
	if h.store.countIdempotencyKeys() != 1 {
		t.Errorf("idempotency keys = %d, want 1", h.store.countIdempotencyKeys())
	}

	// A later replay now returns the stored complete answer without retrying.
	h.store.incomplete = 1
	third, err := h.trusted.Status(ctx, req)
	if err != nil {
		t.Fatalf("later replay = %v", err)
	}
	if third.Cleanup != port.PhysicalCleanupComplete {
		t.Errorf("later replayed Cleanup = %q, want the stored complete answer", third.Cleanup)
	}
}

// The cleanup key is bound to the cleanup operation: reusing a key stored by
// another operation is idempotency_conflict.
func TestStatusCleanupKeyReusedByAnotherOperationConflicts(t *testing.T) {
	h := newHarness(t)
	ctx := context.Background()
	if err := h.store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return tx.InsertIdempotencyKey(ctx, port.IdempotencyRecord{
			Key: "shared-key", Operation: "save", Fingerprint: "other",
			Result: []byte(`{}`), CreatedAt: h.clock.Now().UTC(),
		})
	}); err != nil {
		t.Fatalf("seed key: %v", err)
	}
	_, err := h.trusted.Status(ctx, StatusRequest{Actor: personActor(), Cleanup: true, IdempotencyKey: "shared-key"})
	requireCode(t, err, domain.CodeIdempotencyConflict, "idempotency_key")
	if domain.IsCode(err, domain.CodeInvalidInput) {
		t.Errorf("err = %v, want idempotency_conflict", err)
	}
}

// R1-001: cleanup cannot be combined with another request of status: it is
// invalid_input on cleanup, nothing is written and no cleanup runs.
func TestStatusCleanupCannotBeCombinedWithAnotherRequest(t *testing.T) {
	h := newHarness(t)
	ctx := context.Background()
	base := t.TempDir()

	t.Run("confirm_project_link", func(t *testing.T) {
		_, err := h.trusted.Status(ctx, StatusRequest{
			Actor:   personActor(),
			Cleanup: true,
			ConfirmProjectLink: &ConfirmProjectLinkRequest{
				Path: base, MatchToken: "token",
			},
			IdempotencyKey: "cleanup-and-confirm",
		})
		requireCode(t, err, domain.CodeInvalidInput, "cleanup")
		if h.store.countIdempotencyKeys() != 0 || h.store.countConfirmations() != 0 || h.store.countLocations() != 0 {
			t.Errorf("rejected cleanup+confirm wrote to the store: keys=%d confirmations=%d locations=%d",
				h.store.countIdempotencyKeys(), h.store.countConfirmations(), h.store.countLocations())
		}
		if h.store.state.cleanupToken != "" {
			t.Error("rejected cleanup+confirm ran a cleanup")
		}
	})

	t.Run("path", func(t *testing.T) {
		_, err := h.trusted.Status(ctx, StatusRequest{
			Actor:          personActor(),
			Cleanup:        true,
			Path:           base,
			IdempotencyKey: "cleanup-and-path",
		})
		requireCode(t, err, domain.CodeInvalidInput, "cleanup")
		if h.store.countIdempotencyKeys() != 0 {
			t.Errorf("rejected cleanup+path stored %d idempotency keys", h.store.countIdempotencyKeys())
		}
	})
}
