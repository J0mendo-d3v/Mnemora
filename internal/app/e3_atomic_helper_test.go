package app

import (
	"context"

	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// sqliteFailingStore wraps a real MemoryStore and fails one named port method
// inside the write transaction, so a test proves the transaction rolls back
// every effect of the use case, not just its own step.
type sqliteFailingStore struct {
	store  port.MemoryStore
	failOn string
}

func (s *sqliteFailingStore) WithinTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		return fn(ctx, &sqliteFailingTx{MemoryTx: tx, failOn: s.failOn})
	})
}

func (s *sqliteFailingStore) WithinReadTx(ctx context.Context, fn func(context.Context, port.MemoryTx) error) error {
	return s.store.WithinReadTx(ctx, fn)
}

func (s *sqliteFailingStore) PhysicalCleanup(ctx context.Context) (port.PhysicalCleanupResult, error) {
	return s.store.PhysicalCleanup(ctx)
}

type sqliteFailingTx struct {
	port.MemoryTx
	failOn string
}

func (t *sqliteFailingTx) PutConfirmation(ctx context.Context, record port.ConfirmationRecord) error {
	if t.failOn == "PutConfirmation" {
		return errInjected
	}
	return t.MemoryTx.PutConfirmation(ctx, record)
}

func (t *sqliteFailingTx) UpdateMemory(ctx context.Context, record port.MemoryRecord) error {
	if t.failOn == "UpdateMemory" {
		return errInjected
	}
	return t.MemoryTx.UpdateMemory(ctx, record)
}

func (t *sqliteFailingTx) CloseCase(ctx context.Context, closure port.CaseClosure) (port.CaseRecord, error) {
	if t.failOn == "CloseCase" {
		return port.CaseRecord{}, errInjected
	}
	return t.MemoryTx.CloseCase(ctx, closure)
}

func (t *sqliteFailingTx) InsertIdempotencyKey(ctx context.Context, record port.IdempotencyRecord) error {
	if t.failOn == "InsertIdempotencyKey" {
		return errInjected
	}
	return t.MemoryTx.InsertIdempotencyKey(ctx, record)
}

var _ port.MemoryStore = (*sqliteFailingStore)(nil)
var _ port.MemoryTx = (*sqliteFailingTx)(nil)

func (t *sqliteFailingTx) InsertRelation(ctx context.Context, record port.RelationRecord) error {
	if t.failOn == "InsertRelation" {
		return errInjected
	}
	return t.MemoryTx.InsertRelation(ctx, record)
}

func (t *sqliteFailingTx) InsertCase(ctx context.Context, record port.CaseRecord) error {
	if t.failOn == "InsertCase" {
		return errInjected
	}
	return t.MemoryTx.InsertCase(ctx, record)
}
