import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

export default defineConfig({
  // The worker imports the Python package from the repository root.
  server: { fs: { allow: ['..'] } },
  build: { target: 'es2022', modulePreload: false },
  worker: { format: 'es', plugins: () => [ownCodeOnly()] },
  plugins: [ownCodeOnly()],
});

// The bundles hold only what is in this repository. The build fails if a package, or a helper that
// Vite would add by itself, ends up in one. Pyodide stays outside them, in public/pyodide.
function ownCodeOnly() {
  const root = fileURLToPath(new URL('..', import.meta.url));
  return {
    name: 'own-code-only',
    generateBundle(_, bundle) {
      const modules = Object.values(bundle).flatMap((chunk) => Object.keys(chunk.modules ?? {}));
      const foreign = modules.filter((id) => !id.startsWith(root) || id.includes('node_modules'));
      if (foreign.length) this.error(`not our code: ${JSON.stringify(foreign)}`);
    },
  };
}
