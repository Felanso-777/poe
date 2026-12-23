import { useRef, useCallback } from "react";
import { jsPDF } from "jspdf";
import html2canvas from "html2canvas";

/**
 * Certificate — Formal, professional effort verification certificate.
 * Designed like an official institutional document: clean typography,
 * formal borders, official seal, and no AI-style gradients or effects.
 */

export default function Certificate({ session }) {
  const certRef = useRef(null);

  const downloadPDF = useCallback(async () => {
    const element = certRef.current;
    if (!element) return;

    const canvas = await html2canvas(element, {
      scale: 4,
      useCORS: true,
      logging: false,
      letterRendering: 1,
      backgroundColor: "#ffffff",
    });

    const imgData = canvas.toDataURL("image/png");
    const pdf = new jsPDF({
      orientation: "p",
      unit: "mm",
      format: "a4",
      compress: true,
    });

    const pageWidth = pdf.internal.pageSize.getWidth();   // 210 mm
    const pageHeight = pdf.internal.pageSize.getHeight(); // 297 mm
    const margin = 20;
    const contentWidth = pageWidth - margin * 2;
    const imgHeight = (canvas.height * contentWidth) / canvas.width;

    pdf.addImage(imgData, "PNG", margin, 18, contentWidth, imgHeight);

    const rawId = session.id || session.sessionId || "";
    const safeId = rawId.replace(/[^a-zA-Z0-9]/g, "");
    const fileName = `Certificate_of_Effort_${safeId}.pdf`;
    pdf.save(fileName);
  }, [session]);

  const displayId = session.id || session.sessionId || "";

  // Grade bands mirror analysis/scorer.py (A >= 80, B >= 65, C >= 50, D >= 35).
  const gradeFromScore = (score) => {
    if (score == null) return null;
    if (score >= 80) return "A";
    if (score >= 65) return "B";
    if (score >= 50) return "C";
    if (score >= 35) return "D";
    return "F";
  };
  const grade = session.grade ?? gradeFromScore(session.score);

  const formatTs = (ts) => {
    if (!ts) return "—";
    const d = new Date(Number(ts));
    return d.toLocaleDateString(undefined, {
      year: "numeric",
      month: "long",
      day: "numeric",
    });
  };

  const classifyLabel = (label) => {
    if (!label) return "Not Classified";
    return label
      .replace(/_/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
  };

  const gradeColor = (grade) => {
    switch (grade) {
      case "A": return "#166534"; // emerald-700
      case "B": return "#1d4ed8"; // blue-600
      case "C": return "#d97706"; // amber-600
      case "D": return "#ea580c"; // orange-600
      case "F": return "#dc2626"; // rose-600
      default: return "#475569";  // slate-600
    }
  };

  return (
    <div className="max-w-[800px] mx-auto p-6 md:p-10">
      <div
        ref={certRef}
        className="border-4 border-black bg-white p-10 md:p-16 rounded-none relative"
      >
        {/* Top official border rule */}
        <div className="border-t-2 border-black mt-8 mb-6" />
        <div className="border-t border-black mt-1 mb-10" />

        {/* Header */}
        <div className="text-center mb-12">
          <div className="inline-block border-b-2 border-black pb-2 mb-6">
            <h1 className="text-3xl md:text-4xl font-bold text-black tracking-tight italic">
              CERTIFICATE
            </h1>
            <h2 className="text-xl md:text-2xl font-semibold text-black uppercase tracking-wider">
              of Effort Verification
            </h2>
          </div>
          <p className="text-slate-600 text-sm md:text-base">
            Issued by the Proof of Effort Attestation System
          </p>
        </div>

        {/* Body text */}
        <p className="text-slate-700 text-sm md:text-base leading-relaxed mb-8 text-center">
          This is to certify that the development session identified below has been
          recorded and cryptographically anchored on the AuditLedger blockchain. The
          session&#8217;s Merkle root and report hash are stored immutably on-chain.
        </p>

        {/* Details Table */}
        <table className="w-full border-collapse mb-12 text-sm md:text-base">
          <tbody>
            <tr className="border-b border-black/30">
              <td className="py-4 w-1/3 font-semibold text-black">Session ID</td>
              <td className="py-4 font-mono text-black break-all">{displayId}</td>
            </tr>
            <tr className="border-b border-black/30">
              <td className="py-4 w-1/3 font-semibold text-black">Date Recorded</td>
              <td className="py-4 text-black">{formatTs(session.timestamp)}</td>
            </tr>
            <tr className="border-b border-black/30">
              <td className="py-4 w-1/3 font-semibold text-black">Effort Score</td>
              <td className="py-4 text-black font-mono">
                {session.score != null ? session.score : "—"}
              </td>
            </tr>
            <tr className="border-b border-black/30">
              <td className="py-4 w-1/3 font-semibold text-black">Grade</td>
              <td className="py-4 font-bold text-black" style={{ color: gradeColor(grade) }}>
                {grade ?? "—"}
              </td>
            </tr>
            <tr className="border-b border-black/30">
              <td className="py-4 w-1/3 font-semibold text-black">Classification</td>
              <td className="py-4 text-black">{classifyLabel(session.classification)}</td>
            </tr>
            <tr>
              <td className="py-4 w-1/3 font-semibold text-black">Merkle Root</td>
              <td className="py-4 font-mono text-xs md:text-sm text-black break-all">
                {session.merkleRoot || "—"}
              </td>
            </tr>
          </tbody>
        </table>

        {/* Official Seal */}
        <div className="flex justify-between items-end mb-12">
          <div className="w-24 h-24 rounded-full border-4 border-black flex items-center justify-center relative overflow-hidden">
            <div className="w-20 h-20 rounded-full border-2 border-black/20 flex items-center justify-center">
              <div className="text-[10px] font-bold text-black uppercase tracking-widest text-center leading-tight">
                PROOF<br/>OF<br/>EFFORT
              </div>
            </div>
          </div>
          <div className="text-right">
            <p className="text-xs font-bold text-black uppercase tracking-wider mb-1">
              Authorized Signature
            </p>
            <div className="w-32 h-1 border-b border-black" />
            <p className="text-[10px] text-slate-500 uppercase tracking-wider mt-1">
              Proof of Effort Attestation Authority
            </p>
          </div>
        </div>

        {/* Footer */}
        <div className="border-t-2 border-black pt-6 mt-12">
          <p className="text-[10px] text-slate-500 uppercase tracking-wider text-center">
            This certificate is a formal record of on-chain session attestation.
            Raw activity data, source code, and typed text are not stored on the blockchain.
          </p>
        </div>
      </div>

      {/* Download Button - outside the certificate border, clean */}
      <div className="mt-8 flex justify-center">
        <button
          onClick={downloadPDF}
          className="bg-black text-white px-8 py-3 font-bold uppercase tracking-widest text-sm hover:bg-slate-800 transition shadow-lg rounded-none"
        >
          Download Certificate PDF
        </button>
      </div>
    </div>
  );
}
