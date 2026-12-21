import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Brand } from "../components/Brand";
import { PenPlayer, type Plan } from "../exam/PenPlayer";
import example from "./sheet.png?inline";
import paths from "./paths.json";
import "./demo.css";

const plan: Plan = {
  ...paths,
  pages: paths.pages.map((page) => ({
    ...page,
    items: page.items.map((item) => ({
      ...item,
      lines: item.lines.map((line) =>
        line.map(([x, y, ...rest]): [number, number] => {
          if (
            x === undefined ||
            y === undefined ||
            rest.length ||
            x < 0 ||
            x > 210 ||
            y < 0 ||
            y > 297
          )
            throw new Error("Invalid sample position");
          return [x, y];
        }),
      ),
    })),
  })),
};

export default function Demo() {
  const [step, setStep] = useState(0);
  function go(index: number) {
    setStep(index);
    window.scrollTo(0, 0);
  }
  const { i18n, t } = useTranslation();
  const fr = i18n.language === "fr";
  const words = (en: string, french: string) => (fr ? french : en);
  const labels = fr ? ["Classe", "Barème", "Scans", "Stylo"] : ["Class", "Guide", "Scans", "Pen"];
  const titles = fr
    ? ["Préparer la classe", "Valider le barème", "Vérifier la pile", "Suivre le stylo"]
    : ["Prepare the class", "Approve the guide", "Check the stack", "Watch the pen"];
  const actions = fr
    ? ["Voir le barème", "Approuver cet exemple", "Lancer le stylo virtuel", "Recommencer"]
    : ["View marking guide", "Approve sample guide", "Run virtual pen", "Start again"];
  const offline = window.location.protocol === "file:";
  return (
    <main className="tour" lang={i18n.language}>
      <header>
        <Brand />
        <span>{words("Interactive demo", "Démo interactive")}</span>
        <button
          type="button"
          onClick={() => {
            void i18n.changeLanguage(fr ? "en" : "fr");
          }}
        >
          {fr ? "English" : "Français"}
        </button>
        {!offline && <a href="/">{words("Back to Margin", "Retour à Margin")}</a>}
      </header>
      <div className="tour-grid">
        <section className="tour-brief">
          <div className="tour-caption">
            {t("station.title")} &nbsp; / &nbsp; {words("Chemistry", "Chimie")}
          </div>
          <nav aria-label={words("Demo steps", "Étapes")}>
            {labels.map((label, i) => (
              <button
                key={i}
                type="button"
                aria-current={i === step ? "step" : undefined}
                onClick={() => {
                  go(i);
                }}
              >
                <span>0{i + 1}</span> {label}
              </button>
            ))}
          </nav>
          <h1 aria-live="polite">{titles[step]}</h1>
          {step === 0 && (
            <>
              <p>
                {words(
                  "Create or upload the questions in Margin. Import the class list and give each student their permanent candidate number.",
                  "Créez ou importez les questions dans Margin. Importez la classe et remettez à chaque élève son numéro permanent.",
                )}
              </p>
              <div className="tour-list">
                <div>
                  <b>{words("Form 3 · Chemistry", "3ᵉ · Chimie")}</b>
                  <span>{words("2 students", "2 élèves")}</span>
                </div>
                <div>
                  <span>Ari Demo</span>
                  <b>{paths.code}</b>
                </div>
                <div>
                  <span>Sam Demo</span>
                  <b>0026-5</b>
                </div>
              </div>
              <p>
                {words(
                  "This sample shows Ari’s completed paper. A real Margin master also carries page codes for matching scans.",
                  "Cet exemple montre la copie d’Ari. Le sujet réel comporte aussi des codes de page pour associer les scans.",
                )}
              </p>
            </>
          )}
          {step === 1 && (
            <>
              <p>
                {words(
                  "A teacher checks the points before marking begins. Each correct particle count or indicator detail earns one mark.",
                  "Le professeur valide les critères avant la correction. Chaque réponse correcte vaut un point.",
                )}
              </p>
              <div className="tour-list">
                <div>
                  <b>01 &nbsp; {words("Sodium-23", "Sodium-23")}</b>
                  <b>3</b>
                </div>
                <p>
                  {words(
                    "11 protons, 12 neutrons, 11 electrons.",
                    "11 protons, 12 neutrons, 11 électrons.",
                  )}
                </p>
                <div>
                  <b>02 &nbsp; pH 2</b>
                  <b>3</b>
                </div>
                <p>
                  {words(
                    "Acidic. Blue litmus turns red. Accept equivalent valid tests.",
                    "Acide. Le papier tournesol bleu vire au rouge. Accepter les autres tests valides.",
                  )}
                </p>
              </div>
            </>
          )}
          {step === 2 && (
            <>
              <p>
                {words(
                  "The teacher selects automatic marking with Virtual F100C1. The worker checks each page against the register and holds uncertain papers while the rest continue.",
                  "Le professeur choisit la correction automatique avec le F100C1 virtuel. Les copies incertaines sont isolées et le traitement des autres continue.",
                )}
              </p>
              <div className="tour-list">
                <div>
                  <b>{paths.code} · Ari Demo</b>
                  <span>{words("Matched", "Identifié")}</span>
                </div>
                <div>
                  <b>0026-? </b>
                  <span>{words("Check digit unclear", "Chiffre illisible")}</span>
                </div>
              </div>
              <p>
                {words(
                  "One paper can proceed. The other stays in the review tray. No result is released.",
                  "Une copie peut avancer. L’autre reste à vérifier. Aucun résultat n’est publié.",
                )}
              </p>
            </>
          )}
          {step === 3 && (
            <>
              <p>
                {words(
                  "Follow the red pen as it draws the confirmed sample marks. Every earned point gets a tick. The cross identifies the incorrect neutron count.",
                  "Suivez le tracé des points confirmés de cet exemple. Chaque point gagné reçoit une coche. La croix repère le nombre incorrect de neutrons.",
                )}
              </p>
              <div className="tour-list">
                <div>
                  <b>01 &nbsp; {words("Sodium-23", "Sodium-23")}</b>
                  <b>2 / 3</b>
                </div>
                <p>
                  {words(
                    "Subtract the atomic number from the mass number. 23 − 11 = 12 neutrons.",
                    "Soustraire le numéro atomique du nombre de masse. 23 − 11 = 12 neutrons.",
                  )}
                </p>
                <div>
                  <b>02 &nbsp; pH 2</b>
                  <b>3 / 3</b>
                </div>
                <div className="tour-total">
                  <b>Total</b>
                  <b>{plan.total}</b>
                </div>
              </div>
            </>
          )}
          <button
            className="tour-go"
            type="button"
            onClick={() => {
              go((step + 1) % 4);
            }}
          >
            {actions[step]} <span aria-hidden="true">{step === 3 ? "↺" : "→"}</span>
          </button>
          <small>
            {words(
              "Fictional records and preset scores. No live AI, school data or physical printer is used.",
              "Données et notes fictives. Aucun appel au modèle, accès aux dossiers scolaires ou envoi à une imprimante.",
            )}
          </small>
        </section>
        <section className="tour-stage" aria-label={words("Sample script", "Exemple de copie")}>
          <div className="tour-paper">
            {step === 3 ? (
              <PenPlayer code={paths.code} plan={plan} sample={example} />
            ) : (
              <img
                src={example}
                alt={words(
                  "Completed Chemistry paper. Ari wrote 11 protons, 11 neutrons, 11 electrons and showed that acid turns blue litmus red.",
                  "Copie de chimie. Ari a écrit 11 protons, 11 neutrons, 11 électrons et indiqué que le papier tournesol bleu vire au rouge en milieu acide.",
                )}
              />
            )}
          </div>
        </section>
      </div>
    </main>
  );
}
