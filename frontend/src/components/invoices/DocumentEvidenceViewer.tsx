"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  FileSearch,
  RefreshCw,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { Button, StatusPill } from "@/components/ui/primitives";
import { api, ApiError } from "@/lib/api/client";
import type { BoundingBox, FieldGroundingResult } from "@/lib/api/types";

export function bboxToPercentStyle(bbox: BoundingBox): {
  left: string;
  top: string;
  width: string;
  height: string;
} {
  const clamp = (n: number) => Math.min(1, Math.max(0, n));
  const x0 = clamp(bbox.x0);
  const y0 = clamp(bbox.y0);
  const x1 = clamp(bbox.x1);
  const y1 = clamp(bbox.y1);
  return {
    left: `${(x0 * 100).toFixed(4)}%`,
    top: `${(y0 * 100).toFixed(4)}%`,
    width: `${(Math.max(0, x1 - x0) * 100).toFixed(4)}%`,
    height: `${(Math.max(0, y1 - y0) * 100).toFixed(4)}%`,
  };
}

interface DocumentEvidenceViewerProps {
  orgId: string;
  documentId: string;
  activeField: FieldGroundingResult | null;
  selectedFieldPath: string;
  isManuallyEdited: boolean;
  groundingError: string | null;
  extractionResultId: string;
  groundingResultId: string;
}

export function DocumentEvidenceViewer({
  orgId,
  documentId,
  activeField,
  selectedFieldPath,
  isManuallyEdited,
  groundingError,
  extractionResultId,
  groundingResultId,
}: DocumentEvidenceViewerProps) {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const [mimeType, setMimeType] = useState<string>("");
  const [fileLoading, setFileLoading] = useState<boolean>(true);
  const [fileError, setFileError] = useState<string | null>(null);

  const [numPages, setNumPages] = useState<number>(1);
  const [pageIndex, setPageIndex] = useState<number>(0);
  const [zoomPercent, setZoomPercent] = useState<number>(100);
  const [pdfRenderError, setPdfRenderError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState<number>(0);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const pdfDocRef = useRef<{
    numPages: number;
    getPage: (pageNumber: number) => Promise<{
      getViewport: (opts: { scale: number }) => {
        width: number;
        height: number;
      };
      render: (opts: {
        canvasContext: CanvasRenderingContext2D;
        viewport: unknown;
        canvas: HTMLCanvasElement;
      }) => { promise: Promise<void> };
    }>;
    destroy?: () => Promise<void>;
  } | null>(null);

  const isPdf = mimeType.toLowerCase().includes("pdf");

  const loadFile = useCallback(() => {
    setReloadToken((t) => t + 1);
  }, []);

  // Fetch authenticated document stream and manage temporary Object URL lifecycle
  useEffect(() => {
    const controller = new AbortController();
    let createdUrl: string | null = null;
    let cancelled = false;

    setFileLoading(true);
    setFileError(null);
    setPdfRenderError(null);
    setObjectUrl(null);
    setMimeType("");
    setPageIndex(0);
    setNumPages(1);

    api
      .fetchDocumentFile(orgId, documentId, controller.signal)
      .then(({ blob, mimeType: detectedMime }) => {
        if (cancelled) return;
        createdUrl = URL.createObjectURL(blob);
        setMimeType(detectedMime);
        setObjectUrl(createdUrl);
      })
      .catch((err) => {
        if (cancelled || (err instanceof Error && err.name === "AbortError")) {
          return;
        }
        setFileError(
          err instanceof ApiError
            ? err.message
            : "Unable to load original document."
        );
      })
      .finally(() => {
        if (!cancelled) {
          setFileLoading(false);
        }
      });

    return () => {
      cancelled = true;
      controller.abort();
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [orgId, documentId, reloadToken]);

  // Load PDF document when objectUrl is a PDF
  useEffect(() => {
    if (!objectUrl || !isPdf) return;
    let cancelled = false;

    (async () => {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
        const res = await fetch(objectUrl);
        const buffer = await res.arrayBuffer();
        const loadingTask = pdfjs.getDocument({ data: buffer });
        const doc = await loadingTask.promise;
        if (cancelled) {
          await loadingTask.destroy();
          return;
        }
        pdfDocRef.current = doc as unknown as typeof pdfDocRef.current;
        setNumPages(doc.numPages);
        setPageIndex(0);
      } catch {
        if (!cancelled) {
          setPdfRenderError("Unable to render PDF pages in this browser.");
        }
      }
    })();

    return () => {
      cancelled = true;
      const current = pdfDocRef.current;
      pdfDocRef.current = null;
      void current?.destroy?.();
    };
  }, [objectUrl, isPdf]);

  // Render active PDF page onto canvas
  useEffect(() => {
    if (!isPdf || !pdfDocRef.current || !canvasRef.current || pdfRenderError) {
      return;
    }
    let cancelled = false;

    (async () => {
      try {
        const doc = pdfDocRef.current;
        const canvas = canvasRef.current;
        if (!doc || !canvas) return;
        const page = await doc.getPage(pageIndex + 1);
        if (cancelled) return;
        const scale = zoomPercent / 100;
        const viewport = page.getViewport({ scale });
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        const dpr =
          typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${Math.floor(viewport.width)}px`;
        canvas.style.height = `${Math.floor(viewport.height)}px`;

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        await page.render({
          canvasContext: ctx,
          viewport,
          canvas,
        }).promise;
      } catch {
        if (!cancelled) {
          setPdfRenderError("Failed to render PDF page.");
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [isPdf, pageIndex, zoomPercent, numPages, pdfRenderError]);

  // Automatically jump to the evidence page when selecting a field
  useEffect(() => {
    if (isManuallyEdited || !activeField) return;
    const targetPage =
      activeField.page_index ?? activeField.candidates[0]?.page_index ?? null;
    if (
      targetPage !== null &&
      targetPage >= 0 &&
      targetPage < numPages &&
      targetPage !== pageIndex
    ) {
      setPageIndex(targetPage);
    }
  }, [activeField, isManuallyEdited, numPages, pageIndex]);

  const primaryBoxes: BoundingBox[] =
    !isManuallyEdited &&
    activeField &&
    activeField.status === "grounded" &&
    activeField.page_index === pageIndex
      ? activeField.bboxes
      : [];

  const candidateOverlays: Array<{ bbox: BoundingBox; index: number }> =
    !isManuallyEdited && activeField && activeField.status === "ambiguous"
      ? activeField.candidates.flatMap((cand, idx) =>
          cand.page_index === pageIndex
            ? cand.bboxes.map((bbox) => ({ bbox, index: idx + 1 }))
            : []
        )
      : [];

  return (
    <div className="flex flex-col rounded-[14px] bg-[#0C291E] p-4 text-[#FBF9F5]">
      {/* Viewer Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#164432] pb-3">
        <div>
          <div className="text-[10.5px] font-medium uppercase tracking-[0.09em] text-[#8AA69A]">
            Source Preview &amp; Evidence
          </div>
          <div className="font-tabular mt-0.5 text-[12px] text-[#B8CCC3]">
            Doc {documentId.slice(0, 8)} · Page {pageIndex + 1} / {numPages}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {numPages > 1 && (
            <div className="flex items-center gap-1 rounded-[7px] border border-[#1E543E] bg-[#113527] px-1.5 py-1 text-[12px]">
              <button
                type="button"
                disabled={pageIndex <= 0}
                onClick={() => setPageIndex((p) => Math.max(0, p - 1))}
                className="rounded p-0.5 text-[#B8CCC3] hover:text-white disabled:opacity-40"
                aria-label="Previous page"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <span className="font-tabular px-1 text-[11.5px]">
                {pageIndex + 1}/{numPages}
              </span>
              <button
                type="button"
                disabled={pageIndex >= numPages - 1}
                onClick={() =>
                  setPageIndex((p) => Math.min(numPages - 1, p + 1))
                }
                className="rounded p-0.5 text-[#B8CCC3] hover:text-white disabled:opacity-40"
                aria-label="Next page"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          <div className="flex items-center gap-1 rounded-[7px] border border-[#1E543E] bg-[#113527] px-2 py-1 text-[12px]">
            <button
              type="button"
              onClick={() => setZoomPercent((z) => Math.max(60, z - 15))}
              className="rounded p-0.5 text-[#B8CCC3] hover:text-white"
              aria-label="Zoom out"
            >
              <ZoomOut className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setZoomPercent(100)}
              className="font-tabular px-1.5 text-[11.5px] hover:text-[#C7F464]"
              title="Reset zoom to 100%"
            >
              {zoomPercent}%
            </button>
            <button
              type="button"
              onClick={() => setZoomPercent((z) => Math.min(180, z + 15))}
              className="rounded p-0.5 text-[#B8CCC3] hover:text-white"
              aria-label="Zoom in"
            >
              <ZoomIn className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Document Viewport */}
      <div className="mt-3 max-h-[560px] min-h-[360px] overflow-auto rounded-[10px] border border-[#1E543E] bg-[#113527] p-3">
        {fileLoading ? (
          <div className="flex h-[340px] items-center justify-center text-[13px] text-[#B8CCC3]">
            Loading authenticated document stream...
          </div>
        ) : fileError ? (
          <div className="flex h-[340px] flex-col items-center justify-center gap-3 px-4 text-center">
            <AlertTriangle className="h-6 w-6 text-[#F2D7AE]" />
            <div className="text-[13.5px] font-medium text-[#FBF9F5]">
              Document preview unavailable
            </div>
            <div className="max-w-xs text-[12px] text-[#B8CCC3]">
              {fileError}
            </div>
            <Button size="sm" variant="secondary" onClick={loadFile}>
              <RefreshCw className="h-3.5 w-3.5" />
              Retry
            </Button>
          </div>
        ) : objectUrl && isPdf ? (
          pdfRenderError ? (
            <div className="flex h-[340px] flex-col items-center justify-center gap-2 px-4 text-center text-[12.5px] text-[#B8CCC3]">
              <FileSearch className="h-6 w-6 text-[#8AA69A]" />
              <span>{pdfRenderError}</span>
            </div>
          ) : (
            <div className="flex justify-center">
              <div className="relative inline-block bg-white shadow-md">
                <canvas ref={canvasRef} className="block" />
                {primaryBoxes.map((bbox, idx) => (
                  <div
                    key={`p-${idx}`}
                    data-testid="evidence-bbox"
                    style={bboxToPercentStyle(bbox)}
                    className="bb-evidence-ring pointer-events-none absolute rounded-[3px] border-2 border-[#C7F464] bg-[#C7F464]/20"
                  />
                ))}
                {candidateOverlays.map(({ bbox, index }, idx) => (
                  <div
                    key={`c-${idx}`}
                    data-testid="evidence-candidate-bbox"
                    style={bboxToPercentStyle(bbox)}
                    className="pointer-events-none absolute rounded-[3px] border-2 border-dashed border-[#F2D7AE] bg-[#B76F0F]/20"
                  >
                    <span className="font-tabular absolute -top-4 left-0 rounded bg-[#B76F0F] px-1 text-[9px] font-semibold text-white">
                      C{index}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )
        ) : objectUrl ? (
          <div className="flex justify-center">
            <div
              className="relative inline-block bg-white shadow-md"
              style={{ width: `${zoomPercent}%`, maxWidth: "none" }}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={objectUrl}
                alt="Original invoice document"
                className="block h-auto w-full select-none"
              />
              {primaryBoxes.map((bbox, idx) => (
                <div
                  key={`p-${idx}`}
                  data-testid="evidence-bbox"
                  style={bboxToPercentStyle(bbox)}
                  className="bb-evidence-ring pointer-events-none absolute rounded-[3px] border-2 border-[#C7F464] bg-[#C7F464]/20"
                />
              ))}
              {candidateOverlays.map(({ bbox, index }, idx) => (
                <div
                  key={`c-${idx}`}
                  data-testid="evidence-candidate-bbox"
                  style={bboxToPercentStyle(bbox)}
                  className="pointer-events-none absolute rounded-[3px] border-2 border-dashed border-[#F2D7AE] bg-[#B76F0F]/20"
                >
                  <span className="font-tabular absolute -top-4 left-0 rounded bg-[#B76F0F] px-1 text-[9px] font-semibold text-white">
                    C{index}
                  </span>
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </div>

      {/* Evidence Status Footer */}
      <div className="mt-3 space-y-2 rounded-[10px] border border-[#1E543E] bg-[#113527] p-3 text-[12px]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-tabular font-medium text-[#C7F464]">
            {selectedFieldPath}
          </span>
          {isManuallyEdited ? (
            <StatusPill label="Manual edit · Not AI-grounded" tone="warning" />
          ) : activeField ? (
            <StatusPill
              label={
                activeField.status === "grounded"
                  ? `Grounded (${activeField.match_method})`
                  : activeField.status === "ambiguous"
                    ? `Ambiguous (${activeField.candidates.length} candidates)`
                    : activeField.status === "ungrounded"
                      ? "Ungrounded"
                      : "Missing"
              }
              tone={
                activeField.status === "grounded"
                  ? "lime"
                  : activeField.status === "ambiguous"
                    ? "warning"
                    : "error"
              }
            />
          ) : (
            <StatusPill
              label={groundingError ? "Evidence unavailable" : "No evidence"}
              tone="neutral"
            />
          )}
        </div>

        {!isManuallyEdited && activeField?.matched_text && (
          <div className="text-[#B8CCC3]">
            OCR match:{" "}
            <span className="font-tabular text-[#FBF9F5]">
              &ldquo;{activeField.matched_text}&rdquo;
            </span>
            {activeField.ocr_confidence !== null && (
              <span className="font-tabular ml-2 text-[#8AA69A]">
                (OCR heuristic {activeField.ocr_confidence.toFixed(2)})
              </span>
            )}
          </div>
        )}

        {!isManuallyEdited && activeField?.ambiguity_reason && (
          <div className="text-[#F2D7AE]">{activeField.ambiguity_reason}</div>
        )}

        {groundingError && (
          <div className="text-[#F2D7AE]">{groundingError}</div>
        )}

        <div className="font-tabular border-t border-[#1E543E] pt-2 text-[10.5px] text-[#8AA69A]">
          Extraction {extractionResultId.slice(0, 8)} · Grounding{" "}
          {groundingResultId.slice(0, 8)}
        </div>
      </div>
    </div>
  );
}
