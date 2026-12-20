// Re-export of the single shared resolver used by the real backend e2e suites.
export {
  backendPythonMissingError,
  backendPythonSkipMessage,
  resolveBackendPython,
  type BackendPython,
} from '../../../../tools/e2e/backend-python';
