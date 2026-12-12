export const sizeLabel = (bytes: number) => bytes < 1048576 ? bytes.toLocaleString() + ' B'
  : bytes < 1073741824 ? (bytes / 1048576).toFixed(1) + ' MiB' : (bytes / 1073741824).toFixed(2) + ' GiB'
