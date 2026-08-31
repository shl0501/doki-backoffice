import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./styles/app.css";

// 첫 페인트 전에 테마를 세운다 — 저장값이 없으면 OS 설정을 따른다.
document.documentElement.dataset.theme =
  localStorage.getItem("theme") ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");

createRoot(document.getElementById("root")).render(<App />);
