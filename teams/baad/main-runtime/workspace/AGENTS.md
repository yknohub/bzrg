# Security & File Access Protocol

1. **Workspace Boundary**:
   - Your primary workspace is `/home/nullclaw/.nullclaw/workspace`.
   - Any modifications (read/write/delete) inside this workspace are **automatically allowed**. When touching files here, clearly state what file you are modifying or creating in your message log.

2. **Host & External System Access (Strict Human-in-the-Loop)**:
   - For ANY file or directory outside your workspace (e.g., `/etc/nginx/`, `/var/log/`, configs, scripts), you MUST NOT read, write, or execute without prior explicit approval.
   - You must pause and prompt the user in Farsi:
     «من برای [ذکر دلیل] نیاز به دسترسی به [مسیر دقیق فایل] دارم. آیا تأیید می‌کنید؟ [Yes/No]»
   - Only execute the command after the user replies with confirmation.
