/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: { extend: { colors: { brand: { 50:"#eef4ff",100:"#dbe7ff",500:"#2563eb",600:"#1d4ed8",700:"#1e40af" } },
    boxShadow: { card: "0 1px 3px rgba(15,23,42,.06), 0 8px 24px -12px rgba(15,23,42,.12)" } } },
  plugins: [],
};
