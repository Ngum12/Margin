import { lazy, Suspense, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import App from "./App";
import { AuthProvider } from "./auth/AuthContext";
import "./i18n";
import "./styles.css";
import "./styles/studio.css";

export const Demo = lazy(() => import("./demo/Demo"));
const root = document.getElementById("root");
if (!root) throw new Error("Root element #root not found");

createRoot(root).render(
  <StrictMode>
    {window.location.pathname.replace(/\/$/, "") === "/demo" ? (
      <Suspense fallback={<progress />}>
        <Demo />
      </Suspense>
    ) : (
      <BrowserRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    )}
  </StrictMode>,
);
