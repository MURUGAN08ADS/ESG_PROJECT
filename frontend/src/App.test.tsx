import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { mockGet, mockPost } = vi.hoisted(() => ({ mockGet: vi.fn(), mockPost: vi.fn() }));

vi.mock("axios", () => ({
  default: {
    create: () => ({ get: mockGet, post: mockPost, defaults: { baseURL: "http://localhost/api" } }),
    isAxiosError: () => false,
  },
}));

import App from "./App";

describe("ESG dashboard", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
    mockGet.mockReset();
    mockPost.mockReset();
    mockPost.mockResolvedValue({ data: { id: "workflow-1", status: "completed" } });
    mockGet.mockImplementation(async (path: string) => {
      const responses: Record<string, unknown> = {
        "/documents": [
          {
            id: "doc-1",
            filename: "report.pdf",
            status: "processed",
            evidence_count: 2,
            created_at: "2026-01-01T00:00:00Z",
            company: "Acme",
            reporting_period: "FY2025",
          },
        ],
        "/questionnaires": [{ id: "questionnaire-1", name: "Annual ESG", question_count: 1 }],
        "/agents": [],
        "/workflows": [],
        "/evidence": [{
          id: "evidence-1",
          document_id: "doc-1",
          filename: "report.pdf",
          source_ref: "page:1",
          content: "Electricity consumption: 1000 kWh for FY2025.",
          company: "Acme",
          reporting_period: "FY2025",
        }],
        "/metrics": [],
        "/conflicts": [],
        "/monitoring": {
          call_count: 0,
          input_tokens: 0,
          output_tokens: 0,
          average_latency_ms: 0,
          estimated_cost: 0,
          failed_agent_runs: 0,
          daily: [],
          agent_stats: [],
        },
        "/calculations": [],
      };
      return { data: responses[path] ?? [] };
    });
  });

  it("shows stored workspace totals and document metadata", async () => {
    render(<App />);
    expect(await screen.findByText("Documents processed")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Documents" }));
    expect(await screen.findByText("report.pdf")).toBeTruthy();
    expect(screen.getByText("Acme")).toBeTruthy();
    expect(screen.getByText("FY2025")).toBeTruthy();
  });

  it("submits a workflow calculation with selected evidence and factor provenance", async () => {
    render(<App />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Questionnaires" }))[0]);
    fireEvent.change(screen.getByDisplayValue("Select a questionnaire"), { target: { value: "questionnaire-1" } });
    fireEvent.change(screen.getByPlaceholderText("e.g. Prepare the FY2025 emissions questionnaire for Northstar Group."), {
      target: { value: "Calculate FY2025 Scope 2 emissions" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: /report\.pdf/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Include a deterministic calculation/ }));

    fireEvent.change(screen.getByText("Calculation metric").nextElementSibling!, { target: { value: "Scope 2 electricity emissions" } });
    fireEvent.change(screen.getByText("Calculation type").nextElementSibling!, { target: { value: "scope_2" } });
    fireEvent.change(screen.getByText("Activity value").nextElementSibling!, { target: { value: "1000" } });
    fireEvent.change(screen.getByText("Activity unit").parentElement!.querySelector("input")!, { target: { value: "kWh" } });
    fireEvent.change(screen.getByText("Emission factor").nextElementSibling!, { target: { value: "2" } });
    fireEvent.change(screen.getByText("Factor source").parentElement!.querySelector("input")!, { target: { value: "DEFRA" } });
    fireEvent.change(screen.getByText("Factor version").parentElement!.querySelector("input")!, { target: { value: "2025" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /page:1/ }));
    fireEvent.click(screen.getByRole("button", { name: "Run workflow" }));

    await vi.waitFor(() => expect(mockPost).toHaveBeenCalledWith("/workflows/start", expect.objectContaining({
      calculation_inputs: [expect.objectContaining({
        metric: "Scope 2 electricity emissions",
        input_value: 1000,
        input_unit: "kWh",
        emission_factor: 2,
        factor_source: "DEFRA",
        factor_version: "2025",
        evidence_ids: ["evidence-1"],
      })],
    })));
  });
});
