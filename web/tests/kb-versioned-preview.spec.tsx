import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import KbRetrievalPreview from "@/components/knowledge/KbRetrievalPreview";
import { apiFetch } from "@/lib/api";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/lib/api", () => ({ apiFetch: vi.fn(), apiUrl: (path: string) => path }));

it("retains library scope and the exact indexed version when opening a preview hit", async () => {
  const previous = window.location.href;
  window.history.replaceState(null, "", "/knowledge-bases");
  try {
    vi.mocked(apiFetch).mockResolvedValue(new Response(JSON.stringify({
      sources: [{ title: "Evidence", source: "dir/a b.pdf", document_version: "v2",
        chunk_id: "one", retrieval_ranks: { keyword: 1 } }],
      preview: { channels: {}, sufficiency: "SUFFICIENT" },
    })));
    render(<KbRetrievalPreview kbName="admin:kb:course" />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "query" } });
    fireEvent.click(screen.getByRole("button"));
    expect(await screen.findByRole("link", { name: "Evidence" })).toHaveAttribute(
      "href", "/api/knowledge-bases/admin%3Akb%3Acourse/files/dir/a%20b.pdf?resource_library=true&document_version=v2",
    );
  } finally {
    window.history.replaceState(null, "", previous);
  }
});
