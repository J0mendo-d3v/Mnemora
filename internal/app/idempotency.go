package app

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"

	"github.com/J0mendo-d3v/Mnemora/internal/domain"
	"github.com/J0mendo-d3v/Mnemora/internal/port"
)

// withIdempotency runs one write keyed by an idempotency key (§3, §15).
//
// The key is read before running and stored by the same write function inside
// the write transaction, so a rejected write (which returns before inserting)
// leaves no key and the retry is evaluated again. The fingerprint is computed
// over the request value, which by this point carries only already validated
// and filtered input; it never includes a secret value from an unfiltered
// field.
//
// The stored result is returned by value: the retry answers exactly what the
// first call answered.
func withIdempotency[Req any, Res any](
	ctx context.Context,
	deps Dependencies,
	operation string,
	key string,
	request Req,
	run func(ctx context.Context, tx port.MemoryTx) (Res, error),
) (Res, error) {
	var zero Res
	if key == "" {
		return zero, domain.NewError(domain.CodeInvalidInput, "idempotency_key", nil)
	}
	fingerprint, err := fingerprintOf(operation, request)
	if err != nil {
		return zero, err
	}

	var result Res
	err = deps.Store.WithinTx(ctx, func(ctx context.Context, tx port.MemoryTx) error {
		stored, err := tx.FindIdempotencyKey(ctx, key)
		switch {
		case err == nil:
			// A reduced key (empty fingerprint) is what a deletion left of an
			// operation that referenced the deleted memory: reusing it answers
			// memory_deleted, whatever operation it was (§14).
			if stored.Fingerprint == "" {
				return domain.NewError(domain.CodeMemoryDeleted, "idempotency_key", nil)
			}
			if stored.Operation != operation || stored.Fingerprint != fingerprint {
				return domain.NewError(domain.CodeIdempotencyConflict, "idempotency_key", nil)
			}
			return json.Unmarshal(stored.Result, &result)
		case domain.IsCode(err, domain.CodeNotFound):
			// A fresh key: run the write and store its result in the same
			// transaction, so the key and the effect commit together.
		default:
			return err
		}

		value, err := run(ctx, tx)
		if err != nil {
			return err
		}
		encoded, err := json.Marshal(value)
		if err != nil {
			return err
		}
		insert := port.IdempotencyRecord{
			Key:         key,
			Operation:   operation,
			Fingerprint: fingerprint,
			Result:      encoded,
			CreatedAt:   deps.now(),
		}
		if err := tx.InsertIdempotencyKey(ctx, insert); err != nil {
			// The key could not be stored: return the error so the whole
			// transaction rolls back, including the effects of run.
			return err
		}
		result = value
		return nil
	})
	if err != nil {
		return zero, err
	}
	return result, nil
}

// fingerprintOf hashes the operation and the request so the same key with a
// different request is detected without storing the request itself.
func fingerprintOf(operation string, request any) (string, error) {
	encoded, err := json.Marshal(struct {
		Operation string `json:"operation"`
		Request   any    `json:"request"`
	}{Operation: operation, Request: request})
	if err != nil {
		return "", errors.New("app: encode idempotency fingerprint")
	}
	sum := sha256.Sum256(encoded)
	return hex.EncodeToString(sum[:]), nil
}
