import { TradingDashboard } from "@/components/trading/TradingDashboard";

export const dynamic = "force-dynamic";

export const metadata = {
  title: "Stavlos AI | Risk-First Trading Agent",
  description: "Explainable multi-agent DEX trading: committee debate, deterministic Risk Guardian, Trade Passports.",
};

export default function TradingPage() {
  return <TradingDashboard />;
}
