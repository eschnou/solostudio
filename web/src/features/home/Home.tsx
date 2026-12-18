import { useEffect, useState } from "react";
import { SystemStatus } from "@/app/SystemStatus";
import { BrandMark } from "@/app/Topbar";
import { useSystem } from "@/state/system";
import { Composer } from "./Composer";
import { FilmGrid } from "./FilmGrid";
import "./home.css";

function Offline() {
  return (
    <div className="home-offline" role="status">
      <span className="home-offline__dot" />
      <div>
        <div className="home-offline__title">SoloStudio's backend is not running</div>
        <div className="home-offline__text">
          Start it in a terminal, from the project folder: <code className="mono selectable">uv run solostudio serve</code>. This page
          reconnects by itself.
        </div>
      </div>
    </div>
  );
}

export function Home() {
  const connected = useSystem((s) => s.connected);
  // Give the event stream a moment to connect before calling the backend missing.
  const [patient, setPatient] = useState(true);

  useEffect(() => {
    document.title = "SoloStudio";
    void useSystem.getState().loadProjects();
    const t = window.setTimeout(() => setPatient(false), 1500);
    return () => window.clearTimeout(t);
  }, []);

  return (
    <div className="home">
      <header className="home-bar">
        <div className="home-brand">
          <span className="home-brand__mark">
            <BrandMark />
          </span>
          SoloStudio
        </div>
        <SystemStatus />
      </header>
      <div className="home-scroll scroll-y">
        <div className="home-inner">
          {!connected && !patient && <Offline />}
          <Composer />
          <FilmGrid />
        </div>
      </div>
    </div>
  );
}
