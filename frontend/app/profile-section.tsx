"use client";

import { useEffect, useState } from "react";
import type { FormEvent } from "react";

type Profile = {
  professional: {
    summary: string | null;
    skills: Array<{ name: string; proficiency?: string | null }>;
  };
  preferences: {
    target_roles: string[];
    preferred_country_weights: Record<string, number>;
    work_modes: Array<"remote" | "hybrid" | "on_site">;
  };
  confirmed_fields: string[];
  has_sensitive_information: boolean;
};

type WorkMode = "remote" | "hybrid" | "on_site";

type ProfileStatus = "loading" | "ready" | "empty" | "error";

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isSkill(value: unknown): value is Profile["professional"]["skills"][number] {
  if (!isRecord(value)) {
    return false;
  }
  const proficiency = value.proficiency;
  return (
    typeof value.name === "string" &&
    (proficiency === undefined ||
      proficiency === null ||
      (typeof proficiency === "string" &&
        ["beginner", "intermediate", "advanced", "expert"].includes(
          proficiency,
        )))
  );
}

function isCountryWeights(value: unknown): value is Record<string, number> {
  return (
    isRecord(value) &&
    !Array.isArray(value) &&
    Object.values(value).every(
      (weight) =>
        typeof weight === "number" &&
        Number.isFinite(weight) &&
        weight >= 0 &&
        weight <= 1,
    )
  );
}

function isWorkModes(value: unknown): value is WorkMode[] {
  return (
    isStringArray(value) &&
    value.every((mode) => ["remote", "hybrid", "on_site"].includes(mode))
  );
}

function isProfile(value: unknown): value is Profile {
  if (!isRecord(value)) {
    return false;
  }
  const professional = value.professional;
  const preferences = value.preferences;
  return (
    isRecord(professional) &&
    (typeof professional.summary === "string" || professional.summary === null) &&
    Array.isArray(professional.skills) &&
    professional.skills.every(isSkill) &&
    isRecord(preferences) &&
    isStringArray(preferences.target_roles) &&
    isCountryWeights(preferences.preferred_country_weights) &&
    isWorkModes(preferences.work_modes) &&
    isStringArray(value.confirmed_fields) &&
    typeof value.has_sensitive_information === "boolean"
  );
}

function listFromText(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function formatCountryWeights(weights: Record<string, number>): string {
  return Object.entries(weights)
    .map(([country, weight]) => `${country}=${weight}`)
    .join("\n");
}

function parseCountryWeights(value: string): Record<string, number> {
  const weights: Record<string, number> = {};
  for (const [index, rawLine] of value.split("\n").entries()) {
    const line = rawLine.trim();
    if (!line) {
      continue;
    }
    const [country, rawWeight, extra] = line.split("=");
    const weight = Number(rawWeight);
    if (
      !country?.trim() ||
      !rawWeight?.trim() ||
      extra !== undefined ||
      !Number.isFinite(weight) ||
      weight < 0 ||
      weight > 1
    ) {
      throw new Error(`Country preference line ${index + 1} must use country=weight from 0 to 1.`);
    }
    const normalizedCountry = country.trim();
    if (normalizedCountry in weights) {
      throw new Error(`Country preference line ${index + 1} repeats a country.`);
    }
    weights[normalizedCountry] = weight;
  }
  return weights;
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "detail" in body) {
      const detail = body.detail;
      if (typeof detail === "string") {
        return detail;
      }
      if (Array.isArray(detail)) {
        const messages = detail
          .map((item) =>
            typeof item === "object" &&
            item !== null &&
            "msg" in item &&
            typeof item.msg === "string"
              ? item.msg
              : null,
          )
          .filter((message): message is string => message !== null);
        if (messages.length) {
          return messages.join(" ");
        }
      }
    }
  } catch {
    return `The backend request failed (${response.status}).`;
  }
  return `The backend request failed (${response.status}).`;
}

type ProfileSectionProps = {
  backendUrl: string;
};

export default function ProfileSection({ backendUrl }: ProfileSectionProps) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [status, setStatus] = useState<ProfileStatus>("loading");
  const [profileRefresh, setProfileRefresh] = useState(0);
  const [summary, setSummary] = useState("");
  const [skills, setSkills] = useState("");
  const [targetRoles, setTargetRoles] = useState("");
  const [countryWeights, setCountryWeights] = useState("");
  const [workModes, setWorkModes] = useState<WorkMode[]>([]);
  const [confirmSummary, setConfirmSummary] = useState(false);
  const [confirmRoles, setConfirmRoles] = useState(false);
  const [confirmPersonalDetails, setConfirmPersonalDetails] = useState(false);
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [authorizationToken, setAuthorizationToken] = useState("");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    async function loadProfile() {
      setStatus("loading");
      try {
        const response = await fetch(`${backendUrl}/api/profile`, {
          cache: "no-store",
        });
        if (response.status === 404) {
          if (active) {
            setProfile(null);
            setStatus("empty");
          }
          return;
        }
        if (!response.ok) {
          throw new Error(await errorMessage(response));
        }
        const data: unknown = await response.json();
        if (!isProfile(data)) {
          throw new Error("The backend returned an invalid profile.");
        }
        if (active) {
          setProfile(data);
          setSummary(data.professional.summary ?? "");
          setSkills(data.professional.skills.map((skill) => skill.name).join(", "));
          setTargetRoles(data.preferences.target_roles.join(", "));
          setCountryWeights(
            formatCountryWeights(data.preferences.preferred_country_weights),
          );
          setWorkModes(data.preferences.work_modes);
          setConfirmSummary(data.confirmed_fields.includes("professional.summary"));
          setConfirmRoles(data.confirmed_fields.includes("preferences.target_roles"));
          setStatus("ready");
        }
      } catch (error) {
        if (active) {
          setStatus("error");
          setMessage(
            error instanceof Error ? error.message : "The profile could not be loaded.",
          );
        }
      }
    }
    void loadProfile();
    return () => {
      active = false;
    };
  }, [backendUrl, profileRefresh]);

  function toggleWorkMode(mode: WorkMode) {
    setWorkModes((current) =>
      current.includes(mode)
        ? current.filter((item) => item !== mode)
        : [...current, mode],
    );
  }

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setMessage("");
    try {
      const countries = parseCountryWeights(countryWeights);
      const roles = listFromText(targetRoles);
      const summaryValue = summary.trim();
      const personal: Record<string, unknown> = {};
      if (fullName.trim()) {
        personal.full_name = fullName.trim();
      }
      if (email.trim()) {
        personal.email_addresses = [email.trim()];
      }
      if (phone.trim()) {
        personal.phone_numbers = [phone.trim()];
      }
      const hasPersonalUpdate = Object.keys(personal).length > 0;
      if (hasPersonalUpdate && authorizationToken.trim().length < 32) {
        throw new Error("Enter the local profile token to update private details.");
      }

      const confirmedFields: string[] = [];
      if (confirmSummary && summaryValue) {
        confirmedFields.push("professional.summary");
      }
      if (confirmRoles && roles.length) {
        confirmedFields.push("preferences.target_roles");
      }
      const publicPayload = {
        professional: {
          summary: summaryValue || null,
          skills: listFromText(skills).map((name) => ({ name })),
        },
        preferences: {
          target_roles: roles,
          preferred_country_weights: countries,
          work_modes: workModes,
        },
        confirmed_fields: confirmedFields,
      };
      const publicResponse = await fetch(`${backendUrl}/api/profile`, {
        method: profile ? "PATCH" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(publicPayload),
      });
      if (!publicResponse.ok) {
        throw new Error(await errorMessage(publicResponse));
      }
      const publicData: unknown = await publicResponse.json();
      if (!isProfile(publicData)) {
        throw new Error("The backend returned an invalid profile.");
      }
      setProfile(publicData);
      setStatus("ready");

      if (hasPersonalUpdate) {
        const sensitivePayload: Record<string, unknown> = { personal };
        if (confirmPersonalDetails) {
          sensitivePayload.confirmed_fields = Object.keys(personal).map(
            (field) => `personal.${field}`,
          );
        }
        let sensitiveResponse: Response;
        try {
          sensitiveResponse = await fetch(
            `${backendUrl}/api/profile/sensitive`,
            {
              method: "PUT",
              headers: {
                "Content-Type": "application/json",
                Authorization: `Bearer ${authorizationToken.trim()}`,
              },
              body: JSON.stringify(sensitivePayload),
            },
          );
        } catch (error) {
          const detail =
            error instanceof Error ? error.message : "The request failed.";
          throw new Error(
            `Profile saved, but private details could not be saved: ${detail}`,
          );
        }
        if (!sensitiveResponse.ok) {
          throw new Error(
            `Profile saved, but private details were not saved: ${await errorMessage(sensitiveResponse)}`,
          );
        }
        const sensitiveData: unknown = await sensitiveResponse.json();
        if (!isProfile(sensitiveData)) {
          throw new Error("The backend returned an invalid profile.");
        }
        setProfile(sensitiveData);
        setFullName("");
        setEmail("");
        setPhone("");
        setAuthorizationToken("");
        setConfirmPersonalDetails(false);
      }
      setMessage(
        hasPersonalUpdate
          ? "Profile and private details saved."
          : "Profile saved.",
      );
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "The profile could not be saved.",
      );
    } finally {
      setAuthorizationToken("");
      setSaving(false);
    }
  }

  return (
    <section
      id="profile"
      aria-labelledby="profile-title"
      className="profile-panel mt-5 rounded-2xl border p-6 md:p-8"
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="eyebrow">Personal information</p>
          <h2 id="profile-title" className="mt-3 text-2xl font-medium">
            Profile
          </h2>
        </div>
        <p className="supporting-text">
          {status === "loading"
            ? "Loading profile"
            : status === "error"
              ? "Profile unavailable"
              : profile
                ? "Profile saved locally"
                : "No profile saved yet"}
        </p>
      </div>

      {status === "error" ? (
        <div className="mt-5">
          <p className="profile-message" role="alert">
            {message}
          </p>
          <button
            className="retry-button mt-3 rounded-lg border px-4 py-2"
            onClick={() => {
              setMessage("");
              setProfileRefresh((attempt) => attempt + 1);
            }}
            type="button"
          >
            Retry profile
          </button>
        </div>
      ) : status === "loading" ? (
        <p className="supporting-text mt-5">Connecting to the local profile store.</p>
      ) : (
        <form className="mt-6 space-y-8" onSubmit={saveProfile}>
          <fieldset disabled={saving} className="space-y-5">
            <legend className="sr-only">Professional details and preferences</legend>
            <div className="grid gap-5 md:grid-cols-2">
              <label className="profile-field">
                Professional summary
                <textarea
                  className="profile-input mt-2 min-h-28 w-full rounded-lg border p-3"
                  value={summary}
                  onChange={(event) => setSummary(event.target.value)}
                  rows={4}
                />
              </label>
              <label className="profile-field">
                Skills, separated by commas
                <input
                  className="profile-input mt-2 w-full rounded-lg border p-3"
                  value={skills}
                  onChange={(event) => setSkills(event.target.value)}
                />
              </label>
              <label className="profile-field">
                Target roles, separated by commas
                <input
                  className="profile-input mt-2 w-full rounded-lg border p-3"
                  value={targetRoles}
                  onChange={(event) => setTargetRoles(event.target.value)}
                />
              </label>
              <label className="profile-field">
                Country preferences, one country=weight per line
                <textarea
                  className="profile-input mt-2 min-h-24 w-full rounded-lg border p-3"
                  value={countryWeights}
                  onChange={(event) => setCountryWeights(event.target.value)}
                  placeholder="Country=0.8"
                />
                <span className="supporting-text mt-1 block">
                  Weights range from 0 to 1.
                </span>
              </label>
            </div>

            <fieldset className="space-y-2">
              <legend className="profile-field">Work preferences</legend>
              {(
                [
                  ["remote", "Remote"],
                  ["hybrid", "Hybrid"],
                  ["on_site", "On-site"],
                ] as const
              ).map(([mode, label]) => (
                <label key={mode} className="profile-check">
                  <input
                    className="profile-checkbox"
                    type="checkbox"
                    checked={workModes.includes(mode)}
                    onChange={() => toggleWorkMode(mode)}
                  />
                  {label}
                </label>
              ))}
            </fieldset>

            <div className="space-y-2">
              <p className="profile-field">Confirm details you have checked</p>
              <label className="profile-check">
                <input
                  className="profile-checkbox"
                  type="checkbox"
                  checked={confirmSummary}
                  onChange={(event) => setConfirmSummary(event.target.checked)}
                />
                Professional summary
              </label>
              <label className="profile-check">
                <input
                  className="profile-checkbox"
                  type="checkbox"
                  checked={confirmRoles}
                  onChange={(event) => setConfirmRoles(event.target.checked)}
                />
                Target roles
              </label>
            </div>

            <div className="border-t pt-6">
              <h3 className="text-lg font-medium">Private details</h3>
              <p className="supporting-text mt-2">
                {profile?.has_sensitive_information
                  ? "Private information is encrypted. Stored values are not returned to this screen."
                  : "Private information is encrypted before it is saved."}
                {" "}Leave fields blank to keep existing values.
              </p>
              <div className="mt-4 grid gap-4 md:grid-cols-3">
                <label className="profile-field">
                  Full name
                  <input
                    autoComplete="name"
                    className="profile-input mt-2 w-full rounded-lg border p-3"
                    value={fullName}
                    onChange={(event) => setFullName(event.target.value)}
                  />
                </label>
                <label className="profile-field">
                  Email address
                  <input
                    autoComplete="email"
                    className="profile-input mt-2 w-full rounded-lg border p-3"
                    type="email"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                  />
                </label>
                <label className="profile-field">
                  Phone number
                  <input
                    autoComplete="tel"
                    className="profile-input mt-2 w-full rounded-lg border p-3"
                    type="tel"
                    value={phone}
                    onChange={(event) => setPhone(event.target.value)}
                  />
                </label>
              </div>
              <label className="profile-check mt-4">
                <input
                  className="profile-checkbox"
                  type="checkbox"
                  checked={confirmPersonalDetails}
                  onChange={(event) =>
                    setConfirmPersonalDetails(event.target.checked)
                  }
                />
                I confirm the private details I entered are accurate
              </label>
              <label className="profile-field mt-4 block max-w-lg">
                Local profile token
                <input
                  autoComplete="off"
                  className="profile-input mt-2 w-full rounded-lg border p-3"
                  type="password"
                  value={authorizationToken}
                  onChange={(event) => setAuthorizationToken(event.target.value)}
                />
                <span className="supporting-text mt-1 block">
                  Used only for this update and not saved in the browser.
                </span>
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-4">
              <button
                className="profile-save rounded-lg border px-5 py-3"
                type="submit"
              >
                {saving ? "Saving" : "Save profile"}
              </button>
              <p className="profile-message" role="status" aria-live="polite">
                {message}
              </p>
            </div>
          </fieldset>
        </form>
      )}

      {status === "ready" && profile && (
        <p className="supporting-text mt-5">
          {profile.confirmed_fields.length
            ? `${profile.confirmed_fields.length} field(s) confirmed`
            : "Saved information has not been marked as confirmed"}
        </p>
      )}
    </section>
  );
}
