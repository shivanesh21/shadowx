import React, { useState, useEffect } from 'react';
import {
  Folder,
  File,
  Code2,
  GitCommit,
  Download,
  Copy,
  Check,
  ChevronRight,
  ChevronDown,
  Layers,
  Sparkles,
} from 'lucide-react';
import { fetchFiles, fetchFileContent, getZipDownloadUrl } from '../api/client';
import { FileChangedEvent } from '../types';

interface CodeViewProps {
  runId: string;
  diffEvents: FileChangedEvent[];
}

interface TreeNode {
  name: string;
  path: string;
  isFolder: boolean;
  children: Record<string, TreeNode>;
}

export const CodeView: React.FC<CodeViewProps> = ({ runId, diffEvents }) => {
  const [activeTab, setActiveTab] = useState<'files' | 'diffs'>('files');
  const [fileList, setFileList] = useState<string[]>([]);
  const [selectedFile, setSelectedFile] = useState<string>('');
  const [fileContent, setFileContent] = useState<string>('');
  const [loading, setLoading] = useState<boolean>(false);
  const [copied, setCopied] = useState<boolean>(false);
  const [openFolders, setOpenFolders] = useState<Record<string, boolean>>({});

  // Fetch file list on load
  useEffect(() => {
    if (!runId) return;
    fetchFiles(runId)
      .then((files) => {
        setFileList(files);
        if (files.length > 0 && !selectedFile) {
          // Default to first src/ file or first file
          const defaultFile = files.find((f) => f.startsWith('src/')) || files[0];
          setSelectedFile(defaultFile);
        }
      })
      .catch(() => {});
  }, [runId]);

  // Fetch file content on file select
  useEffect(() => {
    if (!runId || !selectedFile) return;
    setLoading(true);
    fetchFileContent(runId, selectedFile)
      .then((res) => {
        setFileContent(res.content || '');
      })
      .catch(() => {
        setFileContent(`// Unable to read ${selectedFile}`);
      })
      .finally(() => setLoading(false));
  }, [runId, selectedFile]);

  // Build recursive tree from flat file list
  const buildTree = (paths: string[]): TreeNode => {
    const root: TreeNode = { name: 'root', path: '', isFolder: true, children: {} };
    paths.forEach((path) => {
      const parts = path.split('/');
      let curr = root;
      parts.forEach((part, idx) => {
        const isLast = idx === parts.length - 1;
        const currentPath = parts.slice(0, idx + 1).join('/');
        if (!curr.children[part]) {
          curr.children[part] = {
            name: part,
            path: currentPath,
            isFolder: !isLast,
            children: {},
          };
        }
        curr = curr.children[part];
      });
    });
    return root;
  };

  const toggleFolder = (folderPath: string) => {
    setOpenFolders((prev) => ({
      ...prev,
      [folderPath]: prev[folderPath] === undefined ? true : !prev[folderPath],
    }));
  };

  const handleCopy = () => {
    navigator.clipboard.writeText(fileContent);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const renderTree = (node: TreeNode, depth: number = 0) => {
    const sortedChildren = Object.values(node.children).sort((a, b) => {
      if (a.isFolder === b.isFolder) return a.name.localeCompare(b.name);
      return a.isFolder ? -1 : 1;
    });

    return (
      <div className="space-y-0.5">
        {sortedChildren.map((child) => {
          if (child.isFolder) {
            const isOpen = openFolders[child.path] !== false; // default open
            return (
              <div key={child.path}>
                <button
                  onClick={() => toggleFolder(child.path)}
                  style={{ paddingLeft: `${depth * 12 + 8}px` }}
                  className="w-full text-left py-1 pr-2 rounded text-xs font-semibold text-gray-400 hover:text-gray-200 hover:bg-gray-900/60 flex items-center gap-1.5 transition-colors"
                >
                  {isOpen ? (
                    <ChevronDown className="w-3.5 h-3.5 text-gray-500" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 text-gray-500" />
                  )}
                  <Folder className="w-3.5 h-3.5 text-indigo-400" />
                  <span className="truncate">{child.name}</span>
                </button>
                {isOpen && renderTree(child, depth + 1)}
              </div>
            );
          }

          const isSelected = selectedFile === child.path;
          return (
            <button
              key={child.path}
              onClick={() => setSelectedFile(child.path)}
              style={{ paddingLeft: `${depth * 12 + 20}px` }}
              className={`w-full text-left py-1 pr-2 rounded text-xs font-mono flex items-center gap-2 transition-colors ${
                isSelected
                  ? 'bg-indigo-950/60 text-indigo-300 font-semibold border-l-2 border-indigo-500'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-gray-900/40'
              }`}
            >
              <File className="w-3.5 h-3.5 text-gray-500 shrink-0" />
              <span className="truncate">{child.name}</span>
            </button>
          );
        })}
      </div>
    );
  };

  const fileTree = buildTree(fileList);

  return (
    <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
      {/* Top bar: view switch and the ZIP download. */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-gray-800/80 pb-3">
        <div className="flex items-center gap-0.5 rounded-md border border-gray-800/80 bg-gray-950/60 p-0.5">
          <button
            onClick={() => setActiveTab('files')}
            className={`flex items-center gap-1.5 rounded px-2.5 py-1.5 text-xs font-medium transition-colors ${
              activeTab === 'files' ? 'bg-gray-800 text-white' : 'text-gray-500 hover:text-gray-300'
            }`}
          >
            <Code2 className="h-3.5 w-3.5" />
            <span>Files</span>
            <span className="font-mono text-[10px] text-gray-500">{fileList.length}</span>
          </button>

          <button
            onClick={() => setActiveTab('diffs')}
            className={`flex items-center gap-1.5 rounded px-2.5 py-1.5 text-xs font-medium transition-colors ${
              activeTab === 'diffs' ? 'bg-gray-800 text-white' : 'text-gray-500 hover:text-gray-300'
            }`}
          >
            <GitCommit className="h-3.5 w-3.5" />
            <span>Diffs</span>
            <span className="font-mono text-[10px] text-gray-500">{diffEvents.length}</span>
          </button>
        </div>

        <a
          href={getZipDownloadUrl(runId)}
          download
          className="flex items-center gap-1.5 rounded-lg border border-indigo-500/60 bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-indigo-500"
        >
          <Download className="h-3.5 w-3.5" />
          <span>Download ZIP</span>
        </a>
      </div>

      {/* Main tab content */}
      {activeTab === 'files' ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
          {/* File tree */}
          <div className="max-h-[560px] overflow-y-auto rounded-lg border border-gray-800/80 bg-gray-950/50 p-3 md:col-span-1">
            <div className="mb-2 flex items-center gap-1.5 text-[11px] font-medium text-gray-500">
              <Layers className="h-3.5 w-3.5 text-indigo-400/80" />
              <span>Workspace</span>
            </div>
            {fileList.length === 0 ? (
              <div className="py-6 text-center text-xs text-gray-500">
                No workspace files generated yet.
              </div>
            ) : (
              renderTree(fileTree)
            )}
          </div>

          {/* Code viewer */}
          <div className="flex max-h-[560px] flex-col rounded-lg border border-gray-800/80 bg-gray-950/50 p-4 md:col-span-3">
            {/* Viewer header */}
            <div className="mb-3 flex items-center justify-between border-b border-gray-800/80 pb-2">
              <span className="truncate font-mono text-xs font-medium text-gray-200">
                {selectedFile || 'Select a file to inspect'}
              </span>
              {selectedFile && (
                <button
                  onClick={handleCopy}
                  className="flex items-center gap-1 rounded-md border border-gray-800 bg-gray-900 px-2 py-1 text-[11px] text-gray-400 transition-colors hover:text-white"
                >
                  {copied ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                  <span>{copied ? 'Copied' : 'Copy'}</span>
                </button>
              )}
            </div>

            {/* Code lines with line numbers */}
            <div className="flex-1 overflow-auto font-mono text-xs text-gray-300">
              {loading ? (
                <div className="text-center py-20 text-gray-500 animate-pulse">
                  Loading file...
                </div>
              ) : (
                <table className="w-full text-left border-collapse">
                  <tbody>
                    {fileContent.split('\n').map((line, idx) => (
                      <tr key={idx} className="hover:bg-gray-900/40">
                        <td className="w-10 pr-3 text-right text-gray-600 select-none text-[11px] align-top py-0.5">
                          {idx + 1}
                        </td>
                        <td className="pl-3 whitespace-pre text-gray-300 py-0.5 border-l border-gray-900">
                          {line}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      ) : (
        /* Diffs Tab Content */
        <div className="space-y-4 max-h-[560px] overflow-y-auto pr-1">
          {diffEvents.length === 0 ? (
            <div className="text-center py-16 text-xs text-gray-500">
              No file diff events recorded yet.
            </div>
          ) : (
            diffEvents.map((diff, idx) => (
              <div
                key={idx}
                className="rounded-lg border border-gray-800 bg-gray-950 overflow-hidden font-mono text-xs"
              >
                {/* Diff header */}
                <div className="flex items-center justify-between border-b border-gray-800/80 bg-gray-900/60 px-3 py-2">
                  <div className="flex items-center gap-2">
                    <GitCommit className="h-3.5 w-3.5 text-amber-500/80" />
                    <span className="font-medium text-white">{diff.path}</span>
                  </div>
                  {diff.agent_name && (
                    <span className="flex items-center gap-1 rounded border border-gray-800 bg-gray-950 px-1.5 py-0.5 text-[10px] text-gray-400">
                      <Sparkles className="h-3 w-3 text-indigo-400/80" />
                      <span>{diff.agent_name}</span>
                    </span>
                  )}
                </div>

                {/* Diff Lines */}
                <div className="p-3 overflow-x-auto whitespace-pre text-[11px] space-y-0.5">
                  {diff.diff ? (
                    diff.diff.split('\n').map((line, lIdx) => {
                      let lineClass = 'text-gray-400';
                      if (line.startsWith('+')) {
                        lineClass = 'text-emerald-400 bg-emerald-950/30';
                      } else if (line.startsWith('-')) {
                        lineClass = 'text-rose-400 bg-rose-950/30';
                      } else if (line.startsWith('@@')) {
                        lineClass = 'text-cyan-400 font-bold';
                      }
                      return (
                        <div key={lIdx} className={`${lineClass} px-1 rounded`}>
                          {line}
                        </div>
                      );
                    })
                  ) : (
                    <span className="text-gray-500">File created or overwritten directly.</span>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
};
