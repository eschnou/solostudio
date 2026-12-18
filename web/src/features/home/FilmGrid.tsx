import { Copy, FolderOpen, MoreHorizontal, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, fileUrl } from "@/api/client";
import type { ProjectSummary } from "@/api/types";
import { ago, aspectRatio, seconds } from "@/lib/format";
import { navigate } from "@/state/route";
import { useSystem } from "@/state/system";
import { toast } from "@/state/toasts";
import { ConfirmModal, IconButton, Menu } from "@/ui";

function Poster({ film }: { film: ProjectSummary }) {
  const [failed, setFailed] = useState(false);
  const r = aspectRatio(film.aspect);
  // Letterbox other formats into the 16:9 card; near-16:9 frames fill it.
  const frame = { objectFit: Math.abs(r - 16 / 9) < 0.15 ? ("cover" as const) : ("contain" as const) };
  if (film.poster && !failed) {
    return (
      <div className="home-film__poster">
        <img src={fileUrl(film.id, film.poster)} alt="" draggable={false} loading="lazy" style={frame} onError={() => setFailed(true)} />
      </div>
    );
  }
  return (
    <div className="home-film__poster home-film__poster--type">
      <span className="display">{film.title}</span>
    </div>
  );
}

function FilmCard({ film, onDelete }: { film: ProjectSummary; onDelete: (f: ProjectSummary) => void }) {
  const [busy, setBusy] = useState(false);
  const open = () => navigate.project(film.id, "story");
  const meta = [film.shot_count ? seconds(film.duration_s) : null, film.shot_count ? `${film.shot_count} shot${film.shot_count === 1 ? "" : "s"}` : "No shots yet", ago(film.updated_at)]
    .filter(Boolean)
    .join(" · ");
  return (
    <div
      className="home-film"
      role="button"
      tabIndex={0}
      aria-busy={busy}
      onClick={open}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          open();
        }
      }}
    >
      <Poster film={film} />
      <div className="home-film__info">
        <div className="home-film__title truncate">{film.title}</div>
        <div className="home-film__meta mono truncate">{meta}</div>
      </div>
      <div className="home-film__menu" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
        <Menu
          align="end"
          items={[
            {
              label: "Duplicate",
              icon: <Copy />,
              onSelect: async () => {
                setBusy(true);
                try {
                  await api.duplicateProject(film.id);
                  await useSystem.getState().loadProjects();
                  toast.ok(`Duplicated “${film.title}”`);
                } catch (err) {
                  toast.error(err);
                } finally {
                  setBusy(false);
                }
              },
            },
            {
              label: "Show in Finder",
              icon: <FolderOpen />,
              onSelect: () => void api.reveal(film.id).catch(toast.error),
            },
            "separator",
            { label: "Delete", icon: <Trash2 />, danger: true, onSelect: () => onDelete(film) },
          ]}
        >
          {(openMenu) => (
            <IconButton label="More" size="sm" className="home-film__more" onClick={openMenu}>
              <MoreHorizontal />
            </IconButton>
          )}
        </Menu>
      </div>
    </div>
  );
}

export function FilmGrid() {
  const projects = useSystem((s) => s.projects);
  const connected = useSystem((s) => s.connected);
  const [deleting, setDeleting] = useState<ProjectSummary | null>(null);

  if (!projects) {
    if (!connected) return null;
    return (
      <section className="home-films">
        <div className="home-films__head">
          <span className="eyebrow">Films</span>
        </div>
        <div className="home-films__grid">
          {[0, 1, 2].map((i) => (
            <div key={i} className="home-film home-film--skeleton">
              <div className="home-film__poster shimmer" />
              <div className="home-film__info">
                <div className="home-skel" style={{ width: "60%" }} />
                <div className="home-skel" style={{ width: "40%" }} />
              </div>
            </div>
          ))}
        </div>
      </section>
    );
  }

  const sorted = [...projects].sort((a, b) => b.updated_at - a.updated_at);
  return (
    <section className="home-films">
      <div className="home-films__head">
        <span className="eyebrow">Films</span>
        {sorted.length > 0 && <span className="faint mono">{sorted.length}</span>}
      </div>
      {sorted.length === 0 ? (
        <div className="home-films__empty">Your films will appear here. Describe one above to start.</div>
      ) : (
        <div className="home-films__grid">
          {sorted.map((f) => (
            <FilmCard key={f.id} film={f} onDelete={setDeleting} />
          ))}
        </div>
      )}
      {deleting && (
        <ConfirmModal
          title={`Delete “${deleting.title}”?`}
          confirmLabel="Delete film"
          onClose={() => setDeleting(null)}
          onConfirm={async () => {
            try {
              await api.deleteProject(deleting.id);
              await useSystem.getState().loadProjects();
            } catch (err) {
              toast.error(err);
            }
          }}
        >
          The film and everything rendered for it move to the trash folder inside your SoloStudio library. You can
          restore it from there.
        </ConfirmModal>
      )}
    </section>
  );
}
