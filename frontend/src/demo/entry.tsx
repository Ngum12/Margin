import { createRoot } from "react-dom/client";
import "../i18n";
import "../styles.css";
import "../styles/studio.css";
import Demo from "./Demo";

const root = document.getElementById("root");
if (root) createRoot(root).render(<Demo />);
