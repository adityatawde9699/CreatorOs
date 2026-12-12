import { BrandMark } from "@/components/BrandMark";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="auth">
      <div className="auth-card">
        <div className="brand" style={{ padding: 0, fontSize: "1.2rem" }}>
          <BrandMark />
          CreatorOS
        </div>
        {children}
      </div>
    </main>
  );
}
