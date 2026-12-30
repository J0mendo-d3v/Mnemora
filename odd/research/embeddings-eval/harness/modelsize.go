package main

import (
	"os"
	"path/filepath"
	"strings"
)

// modelSize is the on-disk size of the files a model needs: the safetensors
// weights plus the tokenizer for the go-potion models, or the GGUF file for
// Qwen3.
func modelSize(kind, modelDir, gguf string) int64 {
	if strings.EqualFold(kind, "qwen3-0.6b") || strings.EqualFold(kind, "Qwen3-Embedding-0.6B") {
		return fileSize(gguf)
	}
	names := map[string]string{
		"MULTILINGUAL128M":         "MULTILINGUAL128M",
		"potion-multilingual-128M": "MULTILINGUAL128M",
		"BLINKMULTILINGUAL64M":     "BLINKMULTILINGUAL64M",
		"blink-multilingual-64M":   "BLINKMULTILINGUAL64M",
	}[kind]
	if names == "" || modelDir == "" {
		return 0
	}
	return fileSize(filepath.Join(modelDir, names, "model.safetensors")) +
		fileSize(filepath.Join(modelDir, names, "tokenizer.json"))
}

func fileSize(path string) int64 {
	if path == "" {
		return 0
	}
	info, err := os.Stat(path)
	if err != nil {
		return 0
	}
	return info.Size()
}
