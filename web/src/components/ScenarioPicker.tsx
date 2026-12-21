import type { ScenarioMeta } from "../types";

interface Props {
  scenarios: ScenarioMeta[];
  selected: string | null;
  onSelect: (id: string) => void;
  disabled?: boolean;
}

/** Demo scenarios as a radio group: arrow keys move between them, as with any radio group. */
export function ScenarioPicker({ scenarios, selected, onSelect, disabled = false }: Props) {
  return (
    <fieldset className="scenarios" disabled={disabled}>
      <legend>Pick a situation</legend>
      {scenarios.map((s) => (
        <label key={s.id} className={`scenario${selected === s.id ? " is-selected" : ""}`}>
          <input
            type="radio"
            name="scenario"
            value={s.id}
            checked={selected === s.id}
            onChange={() => onSelect(s.id)}
          />
          <span className="scenario-title">{s.title}</span>
          <span className="scenario-story">{s.story}</span>
        </label>
      ))}
    </fieldset>
  );
}
