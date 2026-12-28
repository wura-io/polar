type ImageProps = Omit<
  React.ImgHTMLAttributes<HTMLImageElement>,
  'src' | 'width'
> & {
  src: string | null | undefined
}

export const UploadImage = ({ src, ...props }: ImageProps) => (
  // oxlint-disable-next-line @next/next/no-img-element
  <img src={src || undefined} {...props} />
)
